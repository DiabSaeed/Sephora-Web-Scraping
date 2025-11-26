import sqlite3
import threading
import queue
import os
import time
import datetime
import json
import pandas as pd
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import (TimeoutException, NoSuchElementException, 
                                      StaleElementReferenceException, WebDriverException)
from selenium.webdriver.common.action_chains import ActionChains
from webdriver_manager.chrome import ChromeDriverManager
from bs4 import BeautifulSoup
from urllib.parse import urlparse
from sqlite3 import IntegrityError
import argparse

class Config:
    # Timeout configurations
    WAIT_TIMEOUT = 35
    DELAY_BETWEEN_CLICKS = 2.5
    SCROLL_PAUSE = 1.5
    INITIAL_LOAD_DELAY = 6
    
    # Limits
    MAX_VARIANTS = 20  
    MAX_PHOTOS = 30
    MAX_THREADS = 6
    
    # URLs to skip
    SKIP_URLS = [
        "https://www.sephora.me/sa-ar/shop/gifts/minis-more/summer-vibe/summer-vibe",
    ]
    
    # Storage configuration
    DB_FILE = "sephora_data.db"
    FINAL_EXCEL = "sephora_products_final.xlsx"
    BACKUP_EXCEL = "sephora_products_backup.xlsx"
    SCREENSHOT_DIR = "screenshots"
    LOG_FILE = "scraper.log"
    
    # Target URL
    BASE_URL = "https://www.sephora.me"
    CATEGORY_URL = "/sa-ar/shop/%D8%A7%D9%84%D8%B9%D9%86%D8%A7%D9%8A%D8%A9-%D8%A8%D8%A7%D9%84%D8%A8%D8%B4%D8%B1%D8%A9/C303"

class DatabaseManager:
    def __init__(self):
        self.conn = sqlite3.connect(Config.DB_FILE, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout = 30000")
        self._create_tables()
        
    def _create_tables(self):
        cursor = self.conn.cursor()
        
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT UNIQUE,
                name TEXT,
                brand TEXT,
                price TEXT,
                description TEXT,
                composition TEXT,
                advice TEXT,
                category TEXT,
                variants TEXT,
                images TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                status TEXT DEFAULT 'pending',
                error_message TEXT
            )
        """)
        
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS scraping_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT,
                status TEXT,
                error_message TEXT,
                screenshot_path TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS product_links (
                url TEXT PRIMARY KEY,
                processed BOOLEAN DEFAULT FALSE,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        self.conn.commit()
    
    def save_product(self, product_data):
        try:
            cursor = self.conn.cursor()
            cursor.execute("""
                INSERT OR REPLACE INTO products (
                    url, name, brand, price, description, 
                    composition, advice, category, variants, images, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed')
            """, (
                product_data['url'],
                product_data['name'],
                product_data['brand'],
                product_data['price'],
                product_data['description'],
                product_data['composition'],
                product_data['advice'],
                product_data['category'],
                json.dumps(product_data['variants']),
                json.dumps(product_data['images'])
            ))
            self.conn.commit()
            return True
        except sqlite3.Error as e:
            self.log_error(
                product_data.get('url'), 
                "database_error", 
                str(e),
                product_data.get('screenshot_path')
            )
            return False
    
    def log_error(self, url, status, error_message, screenshot_path=None):
        try:
            self.conn.execute("""
                INSERT INTO scraping_log (url, status, error_message, screenshot_path)
                VALUES (?, ?, ?, ?)
            """, (url, status, error_message, screenshot_path))
            self.conn.commit()
        except sqlite3.Error:
            pass
    
    def is_url_processed(self, url):
        cursor = self.conn.cursor()
        cursor.execute("""
            SELECT 1 FROM products 
            WHERE url = ? AND status = 'completed'
            LIMIT 1
        """, (url,))
        return cursor.fetchone() is not None
    
    def save_links(self, links):
        """Save new links to the database"""
        try:
            cursor = self.conn.cursor()
            cursor.executemany(
                "INSERT OR IGNORE INTO product_links (url) VALUES (?)",
                [(link,) for link in links]
            )
            self.conn.commit()
            return True
        except sqlite3.Error as e:
            self.log_error(None, "save_links_error", str(e))
            return False

    def get_unprocessed_links(self):
        """Get all unprocessed links from database"""
        cursor = self.conn.cursor()
        cursor.execute("""
            SELECT url FROM product_links 
            WHERE processed = FALSE
            ORDER BY created_at
        """)
        return [row[0] for row in cursor.fetchall()]

    def mark_link_processed(self, url):
        """Mark a link as processed"""
        try:
            self.conn.execute("""
                UPDATE product_links 
                SET processed = TRUE 
                WHERE url = ?
            """, (url,))
            self.conn.commit()
            return True
        except sqlite3.Error as e:
            self.log_error(url, "mark_processed_error", str(e))
            return False

    def has_links(self):
        """Check if we have any links stored"""
        cursor = self.conn.cursor()
        cursor.execute("SELECT 1 FROM product_links LIMIT 1")
        return cursor.fetchone() is not None
    
    def import_from_excel(self, excel_path):
        """Import existing records from Excel to SQLite database"""
        try:
            if not os.path.exists(excel_path):
                print(f"Excel file not found: {excel_path}")
                return False
                
            print(f"Importing data from {excel_path}...")
            
            # Read Excel file
            df = pd.read_excel(excel_path)
            imported_count = 0
            
            # Process each row
            for _, row in df.iterrows():
                try:
                    # Extract variants
                    variants = {}
                    for i in range(1, Config.MAX_VARIANTS + 1):
                        name_col = f'Variant Name {i}'
                        url_col = f'Variant URL {i}'
                        if name_col in df.columns and pd.notna(row.get(name_col)):
                            variants[row[name_col]] = row.get(url_col, '')
                    
                    # Extract images
                    images = []
                    for i in range(1, Config.MAX_PHOTOS + 1):
                        img_col = f'Image URL {i}'
                        if img_col in df.columns and pd.notna(row.get(img_col)):
                            images.append(row[img_col])
                    
                    # Prepare product data
                    product_data = {
                        'url': row.get('Link', row.get('URL', '')),
                        'name': row.get('Name', ''),
                        'brand': row.get('Brand', ''),
                        'price': row.get('Price', ''),
                        'description': row.get('Description', ''),
                        'composition': row.get('Composition', ''),
                        'advice': row.get('Advice', ''),
                        'category': row.get('Category', ''),
                        'variants': variants,
                        'images': images
                    }
                    
                    # Skip if URL is missing
                    if not product_data['url']:
                        continue
                        
                    # Insert into database
                    if self.save_product(product_data):
                        imported_count += 1
                        # Mark link as processed
                        self.mark_link_processed(product_data['url'])
                        
                except Exception as e:
                    self.log_error(
                        row.get('Link', row.get('URL', '')),
                        "import_error",
                        str(e)
                    )
                    continue
            
            print(f"✅ Successfully imported {imported_count}/{len(df)} records from Excel")
            return True
            
        except Exception as e:
            print(f"❌ Error importing from Excel: {str(e)}")
            self.log_error(None, "import_error", str(e))
            return False
    
    def export_to_excel(self):
        try:
            # Create backup of previous Excel file
            if os.path.exists(Config.FINAL_EXCEL):
                os.replace(Config.FINAL_EXCEL, Config.BACKUP_EXCEL)
            
            # Read data from SQLite
            query = """
                SELECT 
                    url, name, brand, price, 
                    description, composition, advice, category,
                    variants, images
                FROM products 
                WHERE status = 'completed'
            """
            df = pd.read_sql_query(query, self.conn)
            
            if df.empty:
                print("No completed products to export")
                return False
            
            # Process variants
            variants_data = []
            for variants_json in df['variants']:
                variants = json.loads(variants_json)
                variant_row = {}
                for i, (name, url) in enumerate(variants.items(), 1):
                    variant_row[f'Variant Name {i}'] = name
                    variant_row[f'Variant URL {i}'] = url
                variants_data.append(variant_row)
            
            variants_df = pd.DataFrame(variants_data)
            
            # Process images
            images_data = []
            for images_json in df['images']:
                images = json.loads(images_json)
                image_row = {}
                for i, url in enumerate(images, 1):
                    image_row[f'Image URL {i}'] = url
                images_data.append(image_row)
            
            images_df = pd.DataFrame(images_data)
            
            # Combine all data
            result = pd.concat([
                df.drop(['variants', 'images'], axis=1),
                variants_df,
                images_df
            ], axis=1)
            
            # Reorder columns to match original format
            base_columns = ['url', 'name', 'brand', 'price', 'description', 
                          'composition', 'advice', 'category']
            variant_columns = [col for col in result.columns if 'Variant' in col]
            image_columns = [col for col in result.columns if 'Image URL' in col]
            
            result = result[base_columns + variant_columns + image_columns]
            
            # Save to Excel
            result.to_excel(Config.FINAL_EXCEL, index=False)
            print(f"✅ Data exported to {Config.FINAL_EXCEL}")
            return True
            
        except Exception as e:
            print(f"❌ Error exporting to Excel: {str(e)}")
            # Restore backup if available
            if os.path.exists(Config.BACKUP_EXCEL):
                os.replace(Config.BACKUP_EXCEL, Config.FINAL_EXCEL)
            self.log_error(None, "export_error", str(e))
            return False
    
    def __del__(self):
        self.conn.close()

class SephoraScraper:
    def __init__(self):
        self.db = DatabaseManager()
        self.driver = None
        self.lock = threading.Lock()
        
    def init_driver(self):
        options = Options()
        options.add_argument("--start-maximized")
        options.add_argument("--disable-blink-features=AutomationControlled")
        options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36")
        
        try:
            self.driver = webdriver.Chrome(
                service=Service(ChromeDriverManager().install()), 
                options=options
            )
            return True
        except Exception as e:
            self.db.log_error(None, "driver_init_error", str(e))
            return False
    
    def take_screenshot(self, name):
        try:
            os.makedirs(Config.SCREENSHOT_DIR, exist_ok=True)
            timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"{Config.SCREENSHOT_DIR}/{name}_{timestamp}.png"
            self.driver.save_screenshot(filename)
            return filename
        except Exception as e:
            self.db.log_error(None, "screenshot_error", str(e))
            return None
    
    def safe_find(self, by, value, attempts=3):
        for _ in range(attempts):
            try:
                return self.driver.find_element(by, value)
            except StaleElementReferenceException:
                time.sleep(1)
        raise NoSuchElementException(f"Element not found: {value}")
    
    def safe_find_elements(self, by, value, attempts=3):
        for _ in range(attempts):
            try:
                return self.driver.find_elements(by, value)
            except StaleElementReferenceException:
                time.sleep(1)
        return []
    
    def wait_for_page_load(self, timeout=30):
        try:
            WebDriverWait(self.driver, timeout).until(
                lambda d: d.execute_script("return document.readyState") == "complete"
            )
            return True
        except TimeoutException:
            return False
    
    def get_all_photos(self):
        try:
            script = """
            var container = document.querySelector('div.swiper');
            var slides = container ? container.querySelectorAll('div.swiper-slide') : [];
            var images = [];

            for (var i = 0; i < slides.length; i++) {
                var img = slides[i].querySelector('img');
                if (img && img.src && img.src.includes('/hi-res/')) {
                    images.push(img.src);
                }
            }

            return images;
            """
            return self.driver.execute_script(script)
        except Exception as e:
            self.db.log_error(self.driver.current_url, "get_photos_error", str(e))
            return []
    
    def get_all_variants(self):
        variants_data = {}
        
        try:
            WebDriverWait(self.driver, Config.WAIT_TIMEOUT).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, 'div[data-testid="swiper-slide"]'))
            )
            
            swatches = self.safe_find_elements(By.CSS_SELECTOR, 'div[data-testid="swiper-slide"]')
            
            if not swatches:
                return variants_data
                
            for i in range(min(len(swatches), Config.MAX_VARIANTS)):
                variant_name = f"Variant {i+1}"
                variant_img = ""
                
                try:
                    current_swatches = self.safe_find_elements(By.CSS_SELECTOR, 'div[data-testid="swiper-slide"]')
                    if i >= len(current_swatches):
                        continue
                    
                    swatch = current_swatches[i]
                    
                    try:
                        volume_container = swatch.find_element(By.CSS_SELECTOR, 'div.\\!flex.size-full.flex-col.items-center.justify-center')
                        volume = volume_container.find_element(By.CSS_SELECTOR, 'p.text-xs\\/4.tracking-wide.font-semibold').text.strip()
                        variant_name = volume
                    except:
                        volume = None
                    
                    for attempt in range(3):
                        try:
                            self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", swatch)
                            ActionChains(self.driver).move_to_element(swatch).pause(0.5).click().perform()
                            time.sleep(Config.DELAY_BETWEEN_CLICKS)
                            break
                        except Exception as e:
                            if attempt == 2:
                                raise
                            time.sleep(1)
                    
                    try:
                        color_name = self.safe_find(By.CSS_SELECTOR, 'p.text-xs\\/4.font-medium.rtl\\:font-normal.tracking-wide.line-clamp-1').text.strip()
                        if color_name and not color_name.startswith("Color "):
                            variant_name = f"{color_name} - {volume}" if volume else color_name
                    except:
                        pass
                    
                    try:
                        variant_img = self.safe_find(By.CSS_SELECTOR, 'img.h-auto.w-full.object-cover').get_attribute('src')
                    except:
                        variant_img = ""
                    
                    if variant_name in variants_data:
                        variant_name = f"{variant_name} ({i + 1})"
                    
                    variants_data[variant_name] = variant_img
                    
                except Exception as e:
                    screenshot = self.take_screenshot(f"variant_error_{i+1}")
                    self.db.log_error(
                        self.driver.current_url,
                        "variant_error",
                        f"Variant {i+1}: {str(e)}",
                        screenshot
                    )
                    continue
                
        except Exception as e:
            screenshot = self.take_screenshot("variants_error")
            self.db.log_error(
                self.driver.current_url,
                "variants_error",
                str(e),
                screenshot
            )
        
        return variants_data
    
    def expand_section(self, section_name):
        for attempt in range(3):
            try:
                button = WebDriverWait(self.driver, Config.WAIT_TIMEOUT).until(
                    EC.element_to_be_clickable((By.XPATH, f"//button[contains(., '{section_name}')]"))
                )
                self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", button)
                time.sleep(Config.SCROLL_PAUSE)
                self.driver.execute_script("arguments[0].click();", button)
                time.sleep(1)
                return True
            except Exception as e:
                if attempt == 2:
                    self.db.log_error(
                        self.driver.current_url,
                        "expand_section_error",
                        f"Failed to expand {section_name}: {str(e)}"
                    )
                time.sleep(2)
        return False
    
    def get_section_content(self, section_name):
        for attempt in range(3):
            try:
                if not self.expand_section(section_name):
                    continue
                    
                content_div = WebDriverWait(self.driver, Config.WAIT_TIMEOUT).until(
                    EC.visibility_of_element_located((By.XPATH, 
                        f"//button[contains(., '{section_name}')]/following-sibling::div[1]//div[contains(@class, 'flex flex-col gap-6')]"))
                )
                
                script = """
                function getTextNodes(node) {
                    var textNodes = [];
                    if (node.nodeType === Node.TEXT_NODE && node.textContent.trim() !== '') {
                        textNodes.push(node.textContent.trim());
                    } else {
                        for (var i = 0; i < node.childNodes.length; i++) {
                            textNodes = textNodes.concat(getTextNodes(node.childNodes[i]));
                        }
                    }
                    return textNodes;
                }
                var contentDiv = arguments[0];
                var allText = getTextNodes(contentDiv);
                return allText.join('|||');
                """
                
                raw_text = self.driver.execute_script(script, content_div)
                
                if not raw_text:
                    raw_text = content_div.get_attribute('innerText')
                else:
                    raw_text = raw_text.replace('|||', '\n')
                
                content = '\n'.join(
                    line.strip() 
                    for line in raw_text.split('\n') 
                    if line.strip()
                )
                
                if '<li>' in content_div.get_attribute('innerHTML'):
                    content = content.replace('•', '\n•')
                
                return content
                
            except Exception as e:
                if attempt == 2:
                    self.db.log_error(
                        self.driver.current_url,
                        "section_content_error",
                        f"Failed to get {section_name} content: {str(e)}"
                    )
                time.sleep(1)
        
        return ""
    
    def get_category(self):
        try:
            self.driver.get(self.driver.current_url)  # Refresh page
            time.sleep(Config.INITIAL_LOAD_DELAY)
            
            WebDriverWait(self.driver, Config.WAIT_TIMEOUT).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "p, span, div"))
            )
            
            soup = BeautifulSoup(self.driver.page_source, "html.parser")
            
            target_classes = [
                ['text-base/5', 'font-medium', 'rtl:font-normal', 'tracking-wide', 'md:text-base'],
                ['text-xs/4', 'font-light', 'tracking-wide']
            ]
            
            matched_texts = []
            for tag in soup.find_all(["p", "span", "div"]):
                tag_classes = tag.get("class")
                if tag_classes and any(set(target).issubset(tag_classes) for target in target_classes):
                    text = tag.get_text(strip=True)
                    if text:  
                        matched_texts.append(text)
            
            if len(matched_texts) >= 3:
                return " ".join(matched_texts[2:6])
            return " ".join(matched_texts) or "Category not found"
            
        except Exception as e:
            self.db.log_error(
                self.driver.current_url,
                "category_error",
                str(e)
            )
            return "Category Error"
    
    def scrape_product_page(self, url):
        if any(skip_url in url for skip_url in Config.SKIP_URLS):
            self.db.log_error(url, "skipped", "URL in skip list")
            return None
            
        product_data = {
            'url': url,
            'name': '',
            'brand': '',
            'price': '',
            'description': '',
            'composition': '',
            'advice': '',
            'variants': {},
            'category': '',
            'images': [],
            'screenshot_path': None
        }
        
        try:
            self.driver.get(url)
            if not self.wait_for_page_load(Config.WAIT_TIMEOUT):
                raise TimeoutException("Page load timed out")
            
            time.sleep(Config.INITIAL_LOAD_DELAY)
            
            # Get product name
            try:
                product_data['name'] = self.safe_find(By.TAG_NAME, 'h1').text
            except:
                try:
                    product_data['name'] = self.safe_find(By.CSS_SELECTOR, 'h1.text-xl').text
                except:
                    try:
                        product_data['name'] = self.safe_find(By.CSS_SELECTOR, 'h1').text
                    except:
                        product_data['name'] = "Name not found"
            
            # Get brand
            try:
                product_data['brand'] = self.safe_find(By.XPATH, "//div[contains(@class, 'underline uppercase')]").text
            except:
                try:
                    product_data['brand'] = self.safe_find(By.CSS_SELECTOR, 'div.text-sm.underline.uppercase').text
                except:
                    product_data['brand'] = "Brand not found"
            
            # Get price
            for attempt in range(3):
                try:
                    price_element = WebDriverWait(self.driver, Config.WAIT_TIMEOUT).until(
                        EC.presence_of_element_located((
                            By.XPATH, "//p[contains(@class, 'tracking-wider') and contains(text(), 'ر.س')]")
                        ))
                    product_data['price'] = self.driver.execute_script("return arguments[0].innerText;", price_element).strip()
                    break
                except:
                    if attempt == 2:
                        product_data['price'] = "Price not found"
                    time.sleep(2)
            
            # Get section contents
            product_data['description'] = self.get_section_content('الوصف')
            product_data['composition'] = self.get_section_content('المكونات')
            product_data['advice'] = self.get_section_content('النصائح')
            
            # Get variants and images
            product_data['variants'] = self.get_all_variants()
            product_data['images'] = self.get_all_photos()
            
            # Get category
            product_data['category'] = self.get_category()
            
            return product_data
            
        except Exception as e:
            product_data['error_message'] = str(e)
            product_data['screenshot_path'] = self.take_screenshot("product_page_error")
            self.db.log_error(
                url,
                "scraping_error",
                str(e),
                product_data['screenshot_path']
            )
            return None
    
    def get_product_links(self):
        links = set()
        attempts = 0
        max_attempts = 10
        
        try:
            self.driver.get(Config.BASE_URL + Config.CATEGORY_URL)
            time.sleep(Config.INITIAL_LOAD_DELAY)
            
            # Wait for at least some products to load
            WebDriverWait(self.driver, Config.WAIT_TIMEOUT).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "a.absolute.inset-0"))
            )
            
            last_height = self.driver.execute_script("return document.body.scrollHeight")
            
            while attempts < max_attempts:
                # Scroll to bottom
                self.driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
                time.sleep(Config.SCROLL_PAUSE)
                
                # Check if we've reached the bottom
                new_height = self.driver.execute_script("return document.body.scrollHeight")
                if new_height == last_height:
                    attempts += 1
                last_height = new_height
                
                # Find all current product links
                products = WebDriverWait(self.driver, Config.WAIT_TIMEOUT).until(
                    EC.presence_of_all_elements_located((By.CSS_SELECTOR, "a.absolute.inset-0"))
                )
                current_links = {p.get_attribute('href') for p in products if p.get_attribute('href')}
                
                # Check if we got new links
                new_links = current_links - links
                if not new_links and attempts > 3:
                    break
                    
                links.update(current_links)
                
                # Try to click "Show More" button if exists
                try:
                    load_button = WebDriverWait(self.driver, 2).until(
                        EC.element_to_be_clickable((By.XPATH, "//button[contains(., 'إظهار المزيد')]"))
                    )
                    self.driver.execute_script("arguments[0].scrollIntoView();", load_button)
                    time.sleep(1)
                    self.driver.execute_script("arguments[0].click();", load_button)
                    time.sleep(3)
                    attempts = 0  # Reset attempts if button was clicked
                except:
                    pass
                    
        except Exception as e:
            self.db.log_error(
                Config.BASE_URL + Config.CATEGORY_URL,
                "link_collection_error",
                str(e),
                self.take_screenshot("link_collection_error")
            )
        
        return [
            link for link in links 
            if link and not any(skip_url in link for skip_url in Config.SKIP_URLS)
        ]

    def worker(self, link_queue):
        scraper = SephoraScraper()
        if not scraper.init_driver():
            return
            
        try:
            while not link_queue.empty():
                try:
                    url = link_queue.get_nowait()
                except queue.Empty:
                    break
                    
                try:
                    if self.db.is_url_processed(url):
                        self.db.mark_link_processed(url)
                        continue
                        
                    product_data = scraper.scrape_product_page(url)
                    if product_data and self.db.save_product(product_data):
                        self.db.mark_link_processed(url)
                except Exception as e:
                    self.db.log_error(
                        url,
                        "worker_error",
                        str(e),
                        scraper.take_screenshot("worker_error")
                    )
                finally:
                    link_queue.task_done()
        finally:
            if scraper.driver:
                scraper.driver.quit()

    def run(self, force_collect_links=False):
        start_time = time.time()
        
        # Import existing Excel if exists
        if os.path.exists(Config.FINAL_EXCEL):
            print("Found existing Excel file, importing records...")
            self.db.import_from_excel(Config.FINAL_EXCEL)
        
        # Initialize main driver
        if not self.init_driver():
            return False
            
        try:
            # Get product links (only if needed)
            if force_collect_links or not self.db.has_links():
                print("Collecting product links...")
                product_links = self.get_product_links()
                print(f"Found {len(product_links)} products")
                
                if not product_links:
                    print("No products found")
                    return False
                    
                if not self.db.save_links(product_links):
                    print("Failed to save links to database")
                    return False
            else:
                print("Using previously collected links")
            
            # Get unprocessed links
            product_links = self.db.get_unprocessed_links()
            total_to_process = len(product_links)
            print(f"Found {total_to_process} products to process")
            
            if total_to_process == 0:
                print("All products already processed")
                return True
            
            # Create and process queue
            link_queue = queue.Queue()
            for link in product_links:
                link_queue.put(link)
            
            # Start worker threads
            num_threads = min(Config.MAX_THREADS, total_to_process)
            print(f"Starting {num_threads} workers...")
            threads = []
            for _ in range(num_threads):
                t = threading.Thread(target=self.worker, args=(link_queue,))
                t.daemon = True
                t.start()
                threads.append(t)
            
            # Wait for completion
            link_queue.join()
            
            # Export to Excel
            print("Exporting data to Excel...")
            self.db.export_to_excel()
            
            return True
            
        except Exception as e:
            self.db.log_error(
                None,
                "main_error",
                str(e),
                self.take_screenshot("main_error")
            )
            return False
        finally:
            if self.driver:
                self.driver.quit()
            print(f"Execution time: {time.time() - start_time:.2f} seconds")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument('--force', action='store_true', 
                       help='Force re-collection of product links')
    args = parser.parse_args()
    
    scraper = SephoraScraper()
    success = scraper.run(force_collect_links=args.force)
    
    if success:
        print("✅ Scraping completed successfully")
    else:
        print("❌ Scraping completed with errors")