import os
import sys
import urllib.request
from PIL import Image

sys.stdout.reconfigure(encoding='utf-8')

COVERS_DIR = r"C:\Users\user\Downloads\E-Book Collection\🤖 AI Playground\Covers"

tasks = [
    {
        "filename": "The Tale of Genji - Murasaki Shikibu (Deluxe Unabridged).jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication/v4/41/c8/0a/41c80a96-1b3d-e542-ceb0-7566f882fe27/9781101657621.jpg/3000x3000bb.jpg",
        "desc": "Penguin Classics Deluxe Edition (Unabridged, Royall Tyler translation, ISBN 9781101657621)"
    },
    {
        "filename": "Mahabharata - C. Rajagopalachari (Illustrated Edition).jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication221/v4/0a/8d/aa/0a8daa3a-a8bd-d561-7a13-27b3e74f8c67/9786178781330.jpg/3000x3000bb.jpg",
        "desc": "Digital Illustrated Edition (ISBN 9786178781330)"
    },
    {
        "filename": "The Mahabharata - Penguin Classics.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication211/v4/7f/05/a7/7f05a7bd-1706-ad7e-b003-32502e45a4ad/9781837315215.jpg/3000x3000bb.jpg",
        "desc": "Penguin Classics Master (John D. Smith translation, ISBN 9781837315215)"
    },
    {
        "filename": "The Mahabharata - Carole Satyamurti (Norton).jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication60/v4/65/b0/68/65b068ed-f172-a6d6-d0ec-46cb4ffd2e4f/9780393246452.jpg/3000x3000bb.jpg",
        "desc": "W. W. Norton Master (ISBN 9780393246452)"
    }
]

for t in tasks:
    dest = os.path.join(COVERS_DIR, t["filename"])
    print(f"Downloading: {t['filename']} ...")
    req = urllib.request.Request(t["url"], headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = resp.read()
            with open(dest, "wb") as f:
                f.write(data)
        with Image.open(dest) as im:
            print(f"  -> Saved {t['filename']} ({im.size[0]}x{im.size[1]})")
    except Exception as e:
        print(f"  -> FAILED: {e}")
