import os
import pandas as pd
import sqlite3
import json
import ast
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from webdriver_manager.chrome import ChromeDriverManager
import time
from datetime import datetime
import threading
from queue import Queue
import logging
import re

# Configuration
DATABASE_PATH = 'face.db'
PROCESSED_LINKS = 'processed_links.xlsx'
OUTPUT_DIR = 'products'
SCREENSHOT_DELAY = 3
MAX_PRODUCTS = 2207
LOG_FILE = 'processing_log.txt'
MAX_WORKERS = 6  # Number of concurrent browser instances

# Set up logging
logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s] %(message)s',
    handlers=[
        logging.FileHandler(LOG_FILE),
        logging.StreamHandler()
    ]
)

class BrowserWorker:
    def __init__(self):
        self.logger = logging.getLogger(__name__)
        self.chrome_options = Options()
        self.chrome_options.add_argument("--headless=new")
        self.chrome_options.add_argument("--start-maximized")
        self.chrome_options.add_argument("--disable-blink-features=AutomationControlled")
        self.chrome_options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36")

        # Initialize WebDriver
        self.driver = webdriver.Chrome(
            service=Service(ChromeDriverManager().install()),
            options=self.chrome_options
        )
        self.logger.info("Browser worker initialized")

    def process_url(self, task):
        url, url_type, product_name, variant_name, output_path = task
        
        try:
            self.logger.info(f"Processing {url_type}: {url}")
            self.driver.get(url)
            time.sleep(SCREENSHOT_DELAY)
            
            # Ensure directory exists
            os.makedirs(os.path.dirname(output_path), exist_ok=True)
            
            self.driver.save_screenshot(output_path)
            self.logger.info(f"Saved screenshot to {output_path}")
            return True
        except Exception as e:
            self.logger.error(f"Error processing {url}: {str(e)}")
            return False
        finally:
            # Clear cookies and cache between requests to avoid session issues
            self.driver.delete_all_cookies()

    def close(self):
        self.driver.quit()
        self.logger.info("Browser worker closed")

def sanitize_filename(name):
    """Clean up names for filesystem use"""
    if not isinstance(name, str):
        return "unnamed"
    # Remove special characters and normalize Arabic characters
    name = re.sub(r'[<>:"/\\|?*]', '_', name)
    name = name.strip()
    # Truncate long filenames
    return name[:200]

def parse_variants(variants_data):
    """Parse variants column which may contain JSON or other formats"""
    if variants_data is None:
        return {}
    
    if isinstance(variants_data, dict):
        return variants_data
    
    if isinstance(variants_data, str):
        # Clean the string first
        variants_data = variants_data.strip()
        
        # Try JSON parsing
        try:
            return json.loads(variants_data)
        except json.JSONDecodeError:
            pass
        
        # Try ast.literal_eval for Python-like structures
        try:
            return ast.literal_eval(variants_data)
        except (ValueError, SyntaxError):
            pass
        
        # Handle cases where it might be a list of URLs
        if variants_data.startswith(('http://', 'https://')):
            return {'default_variant': variants_data}
    
    return {}

def parse_filtered_images(images_data):
    """Parse filtered_images column which contains lists of URLs"""
    if images_data is None:
        return []
    
    if isinstance(images_data, list):
        return images_data
    
    if isinstance(images_data, str):
        # Clean the string first
        images_data = images_data.strip()
        
        # Try JSON parsing
        try:
            return json.loads(images_data)
        except json.JSONDecodeError:
            pass
        
        # Try ast.literal_eval for Python-like structures
        try:
            return ast.literal_eval(images_data)
        except (ValueError, SyntaxError):
            pass
        
        # Handle cases where it might be a single URL
        if images_data.startswith(('http://', 'https://')):
            return [images_data]
    
    return []

def process_product(product_data, processed_urls, processed_lock, output_dir):
    """Process a single product with all its variants and images"""
    product_name = sanitize_filename(product_data['name'])
    product_url = product_data.get('url', '')
    
    # Create product directories
    product_dir = os.path.join(output_dir, product_name)
    variants_dir = os.path.join(product_dir, 'Variants')
    images_dir = os.path.join(product_dir, 'Images')
    
    os.makedirs(variants_dir, exist_ok=True)
    os.makedirs(images_dir, exist_ok=True)
    
    tasks = []
    
    # Process variants
    variants_data = parse_variants(product_data.get('variants'))
    
    for variant_name, variant_url in variants_data.items():
        variant_name = sanitize_filename(str(variant_name))
        variant_url = str(variant_url) if variant_url else ''
        
        if not variant_url.startswith(('http://', 'https://')):
            continue
            
        with processed_lock:
            if variant_url in processed_urls:
                logging.info(f"  Skipping processed variant: {variant_name}")
                continue
        
        variant_dir = os.path.join(variants_dir, variant_name)
        screenshot_path = os.path.join(variant_dir, f"{variant_name}.png")
        tasks.append((variant_url, 'variant', product_name, variant_name, screenshot_path))
    
    # Process images
    images_list = parse_filtered_images(product_data.get('filtered_images'))
    
    for i, image_url in enumerate(images_list, 1):
        image_url = str(image_url) if image_url else ''
        
        if not image_url.startswith(('http://', 'https://')):
            continue
            
        with processed_lock:
            if image_url in processed_urls:
                continue
        
        image_name = f"image_{i}.png"
        image_path = os.path.join(images_dir, image_name)
        tasks.append((image_url, 'image', product_name, None, image_path))
    
    return tasks, product_url

def worker(browser, task_queue, processed_urls, processed_df, processed_lock):
    """Worker thread function"""
    while True:
        task = task_queue.get()
        if task is None:  # Sentinel value to stop the worker
            browser.close()
            task_queue.task_done()
            break
        
        url, url_type, product_name, variant_name, output_path = task
        success = browser.process_url(task)
        
        if success:
            with processed_lock:
                new_entry = pd.DataFrame([{
                    'url': url,
                    'type': url_type,
                    'product': product_name,
                    'variant': variant_name,
                    'timestamp': datetime.now()
                }])
                processed_df = pd.concat([processed_df, new_entry], ignore_index=True)
                processed_urls.add(url)
        
        task_queue.task_done()

def load_data_from_db(limit=MAX_PRODUCTS):
    """Load product data from SQLite database"""
    conn = sqlite3.connect(DATABASE_PATH)
    query = f"""
    SELECT 
        name,
        url, 
        variants, 
        filtered_images 
    FROM products 
    LIMIT {limit}
    """
    df = pd.read_sql_query(query, conn)
    conn.close()
    return df

def main():
    # Create directories if they don't exist
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    # Initialize or load processed links
    if os.path.exists(PROCESSED_LINKS):
        processed_df = pd.read_excel(PROCESSED_LINKS)
        processed_urls = set(processed_df['url'].tolist())
    else:
        processed_df = pd.DataFrame(columns=['url', 'type', 'product', 'variant', 'timestamp'])
        processed_urls = set()

    # Read source data from database
    source_df = load_data_from_db()
    logging.info(f"Starting processing of {len(source_df)} products")

    # Create a task queue and worker threads
    task_queue = Queue()
    processed_lock = threading.Lock()
    
    # Create browser workers
    browsers = [BrowserWorker() for _ in range(MAX_WORKERS)]
    
    # Start worker threads
    threads = []
    for browser in browsers:
        t = threading.Thread(
            target=worker,
            args=(browser, task_queue, processed_urls, processed_df, processed_lock)
        )
        t.start()
        threads.append(t)
    
    # Generate tasks
    for _, row in source_df.iterrows():
        product_url = row.get('url', '')
        
        with processed_lock:
            if product_url and product_url in processed_urls:
                logging.info(f"Skipping already processed product: {row['name']}")
                continue
        
        tasks, product_url = process_product(row, processed_urls, processed_lock, OUTPUT_DIR)
        for task in tasks:
            task_queue.put(task)
        
        # Mark product URL as processed after all tasks are generated
        if product_url:  # Only if product_url exists
            with processed_lock:
                new_entry = pd.DataFrame([{
                    'url': product_url,
                    'type': 'product',
                    'product': sanitize_filename(row['name']),
                    'variant': None,
                    'timestamp': datetime.now()
                }])
                processed_df = pd.concat([processed_df, new_entry], ignore_index=True)
                processed_urls.add(product_url)
    
    # Wait for all tasks to complete
    task_queue.join()
    
    # Stop workers
    for _ in range(MAX_WORKERS):
        task_queue.put(None)
    
    for t in threads:
        t.join()
    
    # Save processed links
    processed_df.to_excel(PROCESSED_LINKS, index=False)
    logging.info("Processing completed successfully")
def export_products_with_images(output_file='products_with_images.xlsx'):
    conn = sqlite3.connect(DATABASE_PATH)

    # Read all product data
    query = "SELECT * FROM products"
    all_products_df = pd.read_sql_query(query, conn)

    conn.close()

    # Get list of product folders that have images
    products_with_images = []
    for product_name in os.listdir(OUTPUT_DIR):
        images_path = os.path.join(OUTPUT_DIR, product_name, 'Images')
        if os.path.exists(images_path):
            images = [f for f in os.listdir(images_path) if f.lower().endswith(('.png', '.jpg', '.jpeg'))]
            if images:
                products_with_images.append(product_name)

    # Clean names for matching (sanitize filenames)
    sanitized_names = [sanitize_filename(name) for name in all_products_df['name'].astype(str)]
    all_products_df['sanitized_name'] = sanitized_names

    # Filter only the ones with images
    filtered_df = all_products_df[all_products_df['sanitized_name'].isin(products_with_images)]

    # Drop helper column and export
    filtered_df.drop(columns=['sanitized_name'], inplace=True)
    filtered_df.to_excel(output_file, index=False)
    logging.info(f"Exported {len(filtered_df)} products with images to {output_file}")

if __name__ == "__main__":
    main()
    export_products_with_images()