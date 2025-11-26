import os
from PIL import Image, ImageOps
import numpy as np
from pathlib import Path
import concurrent.futures

def is_mostly_black(pixel, threshold=30):
    """Check if a pixel is mostly black (all channels below threshold)"""
    return all(c < threshold for c in pixel[:3])

def remove_black_borders_and_upscale(image_path):
    """Remove black borders from image and upscale by 2x using PIL"""
    try:
        with Image.open(image_path) as img:
            # Convert to RGB if needed
            if img.mode != 'RGB':
                img = img.convert('RGB')
            
            # Convert to numpy array
            img_array = np.array(img)
            
            # Find rows/columns that are not completely black
            non_black_rows = np.any(img_array > 30, axis=(1, 2))
            non_black_cols = np.any(img_array > 30, axis=(0, 2))
            
            if not np.any(non_black_rows) or not np.any(non_black_cols):
                print(f"Image appears completely black: {image_path}")
                return
            
            # Get crop coordinates
            y0, y1 = np.where(non_black_rows)[0][[0, -1]]
            x0, x1 = np.where(non_black_cols)[0][[0, -1]]
            
            # Add small padding (5px) to avoid cutting too close
            padding = 5
            y0 = max(0, y0 - padding)
            y1 = min(img_array.shape[0], y1 + padding)
            x0 = max(0, x0 - padding)
            x1 = min(img_array.shape[1], x1 + padding)
            
            # Crop the image
            cropped = img.crop((x0, y0, x1, y1))
            
            # Only upscale if the image is too small
            width, height = cropped.size
            if width < 1000 or height < 1000:
                upscaled = cropped.resize((width*2, height*2), Image.Resampling.LANCZOS)
            else:
                upscaled = cropped
                
            # Save with original quality
            upscaled.save(image_path, quality=100)
            
            print(f"Successfully processed: {image_path}")
            
    except Exception as e:
        print(f"Error processing {image_path}: {str(e)}")

def process_directory(directory):
    """Process all PNG images in directory and subdirectories"""
    png_files = []
    for root, _, files in os.walk(directory):
        for file in files:
            if file.lower().endswith(('.png', '.jpg', '.jpeg')):
                full_path = Path(root) / file
                png_files.append(str(full_path))
    
    print(f"Found {len(png_files)} images to process")
    
    # Process images with threading
    with concurrent.futures.ThreadPoolExecutor() as executor:
        executor.map(remove_black_borders_and_upscale, png_files)

if __name__ == "__main__":
    output_directory = "products"  # Your screenshot directory
    
    if not os.path.exists(output_directory):
        print(f"Directory not found: {output_directory}")
    else:
        print("Starting advanced image processing...")
        process_directory(output_directory)
        print("Processing completed!")