import sys, json, urllib.request, urllib.parse

sys.stdout.reconfigure(encoding='utf-8')

books = [
    # General books
    {"title": "Anna Karenina", "author": "Leo Tolstoy", "fn": "Anna Karenina"},
    {"title": "Crime and Punishment", "author": "Fyodor Dostoevsky", "fn": "Crime and Punishment"},
    {"title": "Days at the Morisaki Bookshop", "author": "Satoshi Yagisawa", "fn": "Days at the Morisaki Bookshop"},
    {"title": "Finnegans Wake", "author": "James Joyce", "fn": "Finnegans Wake"},
    {"title": "Heaven", "author": "Mieko Kawakami", "fn": "Heaven"},
    {"title": "In Search of Lost Time", "author": "Marcel Proust", "fn": "In Search of Lost Time"},
    {"title": "Kokoro", "author": "Natsume Soseki", "fn": "Kokoro"},
    {"title": "One Hundred Years of Solitude", "author": "Gabriel Garcia Marquez", "fn": "One Hundred Years of Solitude"},
    {"title": "Siddhartha", "author": "Hermann Hesse", "fn": "Siddhartha"},
    {"title": "Stoner", "author": "John Williams", "fn": "Stoner"},
    {"title": "The Canterbury Tales", "author": "Geoffrey Chaucer", "fn": "The Canterbury Tales"},
    {"title": "The Death of Ivan Ilyich", "author": "Leo Tolstoy", "fn": "The Death of Ivan Ilyich"},
    {"title": "The Gate", "author": "Natsume Soseki", "fn": "The Gate"},
    {"title": "The Master and Margarita", "author": "Mikhail Bulgakov", "fn": "The Master and Margarita"},
    {"title": "The Serviceberry", "author": "Robin Wall Kimmerer", "fn": "The Serviceberry"},
    {"title": "The Tale of Genji", "author": "Murasaki Shikibu", "fn": "The Tale of Genji"},
    # Hindi Epics
    {"title": "Abhijnanashakuntalam The Recognition of Shakuntala", "author": "Kalidasa", "fn": "Abhijnanashakuntalam"},
    {"title": "Mahabharata", "author": "C. Rajagopalachari", "fn": "Mahabharata (Rajagopalachari)"},
    {"title": "Mahabharata Hindi", "author": "Veda Vyasa", "fn": "Mahabharata (Hindi 6 Volumes)"},
    {"title": "Sampoorna Panchatantra Hindi", "author": "Vishnu Sharma", "fn": "Sampoorna Panchatantra"},
    {"title": "Valmiki Ramayana Hindi", "author": "Valmiki", "fn": "Valmiki Ramayana (Gita Press)"},
]

def search_apple(q):
    url = f"https://itunes.apple.com/search?term={urllib.parse.quote(q)}&entity=ebook&limit=3"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            results = []
            for r in data.get("results", []):
                u = r.get("artworkUrl100", "")
                if u:
                    u_high = u.replace("100x100bb.jpg", "3000x3000bb.jpg")
                    results.append({"title": r.get("trackName"), "author": r.get("artistName"), "url": u_high})
            return results
    except Exception as e:
        return []

for b in books:
    q = f"{b['title']} {b['author']}"
    res = search_apple(q)
    print(f"=== {b['fn']} ===")
    if res:
        for r in res[:2]:
            print(f"  MATCH: {r['title']} by {r['author']} -> {r['url']}")
    else:
        print("  NO MATCH on Apple Books")
