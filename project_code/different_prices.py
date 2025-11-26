import sqlite3
import pandas as pd
import time
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from datetime import datetime

DB_PATH = "scraped_products.db"
SOURCE_DB = "body.db"
OUTPUT_EXCEL = "all_products.xlsx"
QUICK_CHECK_TIMEOUT = 5  # Seconds to wait for quick variant check

def get_driver():
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36")
    driver = webdriver.Chrome(options=options)
    driver.set_page_load_timeout(30)
    return driver

def init_results_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    
    # Drop existing table if it has wrong schema
    cur.execute("DROP TABLE IF EXISTS variants")
    
    # Create new table with correct schema
    cur.execute("""
        CREATE TABLE variants (
            product_name TEXT,
            variant_name TEXT,
            price TEXT,
            scraped_at TEXT,
            url TEXT,
            status TEXT
        )
    """)
    conn.commit()
    conn.close()

def save_to_db(product_name, variants, url, status="success"):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    now = datetime.now().isoformat()
    
    try:
        if variants:
            for variant, price in variants.items():
                cur.execute("""
                    INSERT INTO variants VALUES (?, ?, ?, ?, ?, ?)
                """, (product_name, variant, price, now, url, status))
        else:
            cur.execute("""
                INSERT INTO variants (product_name, scraped_at, url, status)
                VALUES (?, ?, ?, ?)
            """, (product_name, now, url, status))
        
        conn.commit()
    except sqlite3.Error as e:
        print(f"Database error: {e}")
        # If error occurs, recreate the table and try again
        init_results_db()
        save_to_db(product_name, variants, url, status)
    finally:
        conn.close()

def get_links(db_name):
    conn = sqlite3.connect(db_name)
    cur = conn.cursor()
    cur.execute("SELECT name, url FROM products WHERE name IS NOT NULL AND url IS NOT NULL")
    rows = cur.fetchall()
    conn.close()
    return rows

def quick_variant_check(driver):
    """Quickly check if variants exist without waiting too long"""
    try:
        # First quick check - look for any variant containers
        containers = WebDriverWait(driver, 2).until(
            EC.presence_of_all_elements_located((By.XPATH, 
                "//div[contains(@class, 'flex-col') and contains(@class, 'items-center')]"))
        )
        return bool(containers)
    except:
        try:
            # Fallback check - look for any price elements
            prices = driver.find_elements(By.XPATH, "//p[contains(@class, 'font-semibold')]")
            return len(prices) >= 2
        except:
            return False

def scrape_variants(driver):
    """Thorough scraping when we know variants exist"""
    variants = {}
    try:
        containers = WebDriverWait(driver, 5).until(
            EC.presence_of_all_elements_located((By.XPATH,
                "//div[contains(@class, 'flex-col') and contains(@class, 'items-center')]"))
        )
        
        for container in containers:
            try:
                ps = container.find_elements(By.XPATH, ".//p[contains(@class, 'font-semibold')]")
                if len(ps) >= 2:
                    name = ps[0].text.strip()
                    price = ps[1].text.strip()
                    variants[name] = price
            except:
                continue
                
    except Exception as e:
        print(f"Scraping error: {str(e)}")
    
    return variants

def process_product(product_name, url):
    driver = None
    try:
        driver = get_driver()
        print(f"🔍 Checking: {product_name}")
        
        # Load the page with timeout
        driver.set_page_load_timeout(15)
        driver.get(url)
        
        # Quick check for variants
        has_variants = quick_variant_check(driver)
        
        if not has_variants:
            print(f"⏩ No variants found, skipping: {product_name}")
            save_to_db(product_name, None, url, "no_variants")
            return
        
        # If we get here, variants exist - do thorough scraping
        print(f"🔄 Variants detected, scraping: {product_name}")
        
        # Scroll to trigger lazy loading
        driver.execute_script("window.scrollTo(0, 300)")
        time.sleep(0.5)
        
        variants = scrape_variants(driver)
        
        if variants:
            save_to_db(product_name, variants, url)
            print(f"✅ Saved {len(variants)} variants for {product_name}")
        else:
            save_to_db(product_name, None, url, "scrape_failed")
            print(f"⚠️ Found variants but couldn't scrape: {product_name}")
            
    except Exception as e:
        print(f"❌ Error processing {product_name}: {str(e)}")
        save_to_db(product_name, None, url, f"error: {str(e)}")
    finally:
        if driver:
            driver.quit()

def export_to_excel():
    conn = sqlite3.connect(DB_PATH)
    df = pd.read_sql_query("SELECT * FROM variants", conn)
    conn.close()

    if not df.empty:
        df.to_excel(OUTPUT_EXCEL, index=False)
        print(f"📊 Exported data to {OUTPUT_EXCEL}")
    else:
        print("⚠️ No data to export")

def main():
    # Always initialize database at start to ensure correct schema
    init_results_db()
    
    products = get_links(SOURCE_DB)
    
    for name, url in products:
        process_product(name, url)
    
    export_to_excel()

if __name__ == "__main__":
    main()