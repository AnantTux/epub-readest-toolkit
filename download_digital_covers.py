import os
import sys
import json
import urllib.request
import urllib.parse
from PIL import Image

sys.stdout.reconfigure(encoding='utf-8')

COVERS_DIR = r"C:\Users\user\Downloads\E-Book Collection\🤖 AI Playground\Covers"
os.makedirs(COVERS_DIR, exist_ok=True)

# List of books and their targeted digital retail cover URLs
cover_tasks = [
    {
        "filename": "Anna Karenina - Leo Tolstoy.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication221/v4/8c/8b/77/8c8b77f0-13ba-a847-c3ca-1bca83d1d417/9781101042472.d.jpg/3000x3000bb.jpg",
        "desc": "Penguin Classics Deluxe (Pevear & Volokhonsky translation)"
    },
    {
        "filename": "Crime and Punishment - Fyodor Dostoevsky.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication4/v4/6e/4f/4e/6e4f4e8c-a6e4-52bb-3fd7-2b11e291a45a/9780307829603.jpg/3000x3000bb.jpg",
        "desc": "Vintage Classics / Knopf (Pevear & Volokhonsky translation, ISBN 9780307829603)"
    },
    {
        "filename": "Days at the Morisaki Bookshop - Satoshi Yagisawa.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication112/v4/46/fb/28/46fb28d7-2103-19ad-9b2c-3b9743b366e0/9780063278684.jpg/3000x3000bb.jpg",
        "desc": "HarperCollins Retail Master (ISBN 9780063278684)"
    },
    {
        "filename": "Finnegans Wake - James Joyce.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication123/v4/fa/f5/10/faf5107b-fb6f-df2f-653b-f18c6d7c4a2b/9780241246542.jpg/3000x3000bb.jpg",
        "desc": "Penguin Modern Classics (ISBN 9780241246542)"
    },
    {
        "filename": "Heaven - Mieko Kawakami.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication112/v4/72/8a/73/728a73d2-6dae-70e9-81c7-109ebb5717c0/9781609456306.jpg/3000x3000bb.jpg",
        "desc": "Europa Editions Master (ISBN 9781609456306)"
    },
    {
        "filename": "In Search of Lost Time - Marcel Proust.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication/v4/4c/22/30/4c2230a0-5060-9274-97e7-db30f61c59c0/9780679645689.jpg/3000x3000bb.jpg",
        "desc": "Modern Library Complete 6-Book Bundle (ISBN 9780679645689)"
    },
    {
        "filename": "Kokoro - Natsume Soseki.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication116/v4/48/cf/0b/48cf0b28-ba65-1948-22cb-43d2386618e8/9781101195819.d.jpg/3000x3000bb.jpg",
        "desc": "Penguin Classics Deluxe (Meredith McKinney translation, ISBN 9781101195819)"
    },
    {
        "filename": "One Hundred Years of Solitude - Gabriel Garcia Marquez.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication211/v4/16/8d/09/168d0914-c02b-3615-eaf9-7c32e30c20d4/fvdb.jpg/3000x3000bb.jpg",
        "desc": "Harper Perennial Modern Classics Digital Retail Master"
    },
    {
        "filename": "Siddhartha - Hermann Hesse.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication/v4/9c/2c/01/9c2c01c0-e42c-879e-093f-29c31bca4184/9780811219761.jpg/3000x3000bb.jpg",
        "desc": "New Directions Master (Hilda Rosner translation, ISBN 9780811219761)"
    },
    {
        "filename": "Stoner - John Williams.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication125/v4/bf/1f/bc/bf1fbcda-11b3-4cee-2909-1104ebe422b6/9781590173930.jpg/3000x3000bb.jpg",
        "desc": "NYRB Classics Master (ISBN 9781590173930)"
    },
    {
        "filename": "The Canterbury Tales - Geoffrey Chaucer.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication124/v4/b4/3c/88/b43c8860-55bc-0cc4-30fe-46c3cef192c4/9781101663769.d.jpg/3000x3000bb.jpg",
        "desc": "Penguin Classics Deluxe (Nevill Coghill translation, ISBN 9781101663769)"
    },
    {
        "filename": "The Death of Ivan Ilyich and Other Stories - Leo Tolstoy.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication128/v4/10/97/eb/1097eb9c-13f2-8d30-43cc-6c59ca0242c4/9780141912455.jpg/3000x3000bb.jpg",
        "desc": "Penguin Classics (Anthony Briggs & David McDuff translation, ISBN 9780141912455)"
    },
    {
        "filename": "The Gate - Natsume Soseki.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication125/v4/23/19/c8/2319c8cd-949a-452f-872c-6f3bb7991865/9781590176009.jpg/3000x3000bb.jpg",
        "desc": "NYRB Classics Master (William F. Sibley translation, ISBN 9781590176009)"
    },
    {
        "filename": "The Master and Margarita - Mikhail Bulgakov.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication18/v4/93/d9/29/93d929f7-5a04-6915-0554-fc97798be1ce/9781524704124.jpg/3000x3000bb.jpg",
        "desc": "Penguin Classics Deluxe (50th Anniversary Edition, art by Christopher Conn Askew, ISBN 9781524704124)"
    },
    {
        "filename": "The Serviceberry - Robin Wall Kimmerer.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication221/v4/e2/f6/a7/e2f6a7f2-1fb5-6876-322e-c68be7b9d988/9781668072257.jpg/3000x3000bb.jpg",
        "desc": "Scribner / Simon & Schuster Master (ISBN 9781668072257)"
    },
    {
        "filename": "The Tale of Genji - Murasaki Shikibu.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication211/v4/57/2c/34/572c3463-56e8-a5fd-43a3-fdf849ce6102/9781101097397.d.jpg/3000x3000bb.jpg",
        "desc": "Penguin Classics Deluxe (Royall Tyler translation, ISBN 9781101097397)"
    },
    # Hindi Epics
    {
        "filename": "Abhijnanashakuntalam - Kalidasa.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication211/v4/af/e3/ef/afe3ef40-8ea1-a88b-7571-b1520ca30859/9789354408014.d.jpg/3000x3000bb.jpg",
        "desc": "Fingerprint Classics Digital Retail Master (ISBN 9789354408014)"
    },
    {
        "filename": "Mahabharata - C. Rajagopalachari.jpg",
        "url": "https://is1-ssl.mzstatic.com/image/thumb/Publication3/v4/3a/1c/5c/3a1c5c37-7bf1-f0f4-c156-9c915c19807b/The_MahabharataHD.jpg/3000x3000bb.jpg",
        "desc": "Bharatiya Vidya Bhavan HD Master"
    }
]

print("=== Starting Digital Retail Cover Download ===")
for task in cover_tasks:
    dest = os.path.join(COVERS_DIR, task["filename"])
    print(f"Downloading: {task['filename']} ...")
    req = urllib.request.Request(task["url"], headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = resp.read()
            with open(dest, "wb") as f:
                f.write(data)
        with Image.open(dest) as im:
            print(f"  -> Saved {task['filename']} ({im.size[0]}x{im.size[1]}, {task['desc']})")
    except Exception as e:
        print(f"  -> FAILED {task['filename']}: {e}")
