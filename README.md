# Market-Intelligence-Data-Pipeline

## Project Overview
This is a Python project that scrapes detailed product data from the Sephora website. It demonstrates advanced web scraping techniques using Selenium, image processing, multithreading, and structured data storage in SQLite and Excel.

---

## Objective
The goal of this project is to automatically collect detailed information about Sephora products, including:
- Product names, brands, and prices
- Variants (colors, sizes, or versions)
- Product descriptions, compositions, and advice
- High-quality images
- Product categories

All this data is stored in a **SQLite database** and exported to a well-structured **Excel file**.

---

## Features

1. **Product Data Scraping**  
   - Extract product names, prices, brands, descriptions, composition, advice, and category.  
   - Handles multiple product pages dynamically.

2. **Variants Scraping**  
   - Scrapes different product variations (colors, sizes).  
   - Maps variants correctly to their images.

3. **Image Extraction and Processing**  
   - Downloads all product images.  
   - Optionally processes images to remove unwanted backgrounds or enhance quality.

4. **Multithreading for Efficiency**  
   - Processes multiple products in parallel using configurable threads.

5. **Data Storage**  
   - Stores all scraped data in **SQLite** for easy management.  
   - Exports structured data to Excel with all variants and image URLs.

6. **Error Handling and Logging**  
   - Automatically logs errors during scraping and saves screenshots for debugging.  
   - Skips problematic URLs to prevent crashes.

---

## Technologies Used
- **Python 3.x**  
- **Selenium** – Dynamic web scraping  
- **BeautifulSoup** – HTML parsing  
- **Pandas** – Data handling and Excel export  
- **SQLite** – Data storage  
- **OpenCV / PIL (optional)** – Image processing  
- **WebDriver Manager** – Automatic ChromeDriver setup  
- **Threading & Queue** – Multithreaded scraping  

---

## How It Works
1. Collects all product links from a target Sephora category page.
2. Saves links in SQLite and checks if they were already processed.
3. Each product page is scraped:
   - Extracts name, brand, price, description, composition, advice, category.
   - Extracts all variants and their images.
   - Downloads and optionally processes product images.
4. Errors during scraping are logged with screenshots.
5. All data is stored in SQLite and exported to a clean Excel file.

---

## Configuration
Key configurations are set in `Config` class:
- **Timeouts** and delays for page loading and clicking.
- **Maximum number of variants and photos** per product.
- **Threads** for concurrent scraping.
- **Database and Excel file paths.**

----

## Key Learnings / Value
- Handling dynamic content on complex websites.
- Extracting product variants and mapping them to images.
- Processing large amounts of data efficiently using multithreading.
- Managing structured data in SQLite and exporting to Excel.
- Implementing error handling and debugging for web scraping projects.

---

## How to Run
```bash
python sephora_scraper.py --force
```
