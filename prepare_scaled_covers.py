import sys, os, zipfile, io, re, json, shutil
from PIL import Image

sys.stdout.reconfigure(encoding='utf-8')

# 1. Prepare images (scale to 1400x2100)
cov_dir = r"C:\Users\user\Downloads\E-Book Collection\🤖 AI Playground\cover"
temp_dir = r"C:\Users\user\.gemini\antigravity\brain\cf0505c1-61d8-4579-9448-cc04337729e3\scaled_covers"
os.makedirs(temp_dir, exist_ok=True)

def scale_cover(src_path, dst_path):
    im = Image.open(src_path).convert('RGB')
    scaled = im.resize((1400, 2100), Image.Resampling.LANCZOS)
    scaled.save(dst_path, 'JPEG', quality=95)
    print(f"Scaled {os.path.basename(src_path)} -> 1400x2100")
    return dst_path

# Scaled fanfic covers:
cov_handkerchief = scale_cover(os.path.join(cov_dir, "The Handkerchief.png"), os.path.join(temp_dir, "handkerchief_cov.jpg"))
cov_chosen = scale_cover(os.path.join(cov_dir, "Not Another Chosen One - HD (Cropped).png"), os.path.join(temp_dir, "chosen_cov.jpg"))
cov_heiress = scale_cover(os.path.join(cov_dir, "The Heiress of Slytherin - HD.png"), os.path.join(temp_dir, "heiress_cov.jpg"))

print("All 3 fanfic covers scaled to 1400x2100 successfully!")
