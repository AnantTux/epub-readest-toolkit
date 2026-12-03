import sys, os, zipfile, io, re, json, shutil
sys.stdout.reconfigure(encoding='utf-8')

# 1. Update library.json language for Hindi Epics
lib_path = r'C:\Users\user\AppData\Roaming\com.bilingify.readest\Readest\Books\library.json'
with open(lib_path, 'r', encoding='utf-8') as f:
    lib = json.load(f)

lang_map = {
    'Valmiki Ramayana (Code 77)': {'lang': 'hi', 'tags': ['Valmiki', 'Hindu Epics', 'Ramayana', 'Hindi Literature', 'Sacred Text', 'Gita Press']},
    'Mahabharata (6 Volumes Set in Hindi)': {'lang': 'hi', 'tags': ['Veda Vyasa', 'Hindu Epics', 'Mahabharata', 'Hindi Literature', 'Sacred Text', 'Gita Press']},
    'Sampoorna Panchatantra (Hindi Edition)': {'lang': 'hi', 'tags': ['Vishnu Sharma', 'Panchatantra', 'Fables', 'Hindi Literature', 'Indian Classics']},
    'Abhijnanashakuntalam: The Recognition of Shakuntala': {'lang': 'sa', 'tags': ['Kalidasa', 'Classical Sanskrit Literature', 'Plays', 'Drama', 'Penguin Classics']},
    'Mahabharata': {'lang': 'en', 'tags': ['C. Rajagopalachari', 'Hindu Epics', 'Mahabharata', 'Indian Classics', 'Retelling']}
}

for b in lib:
    t = b.get('title')
    if t in lang_map:
        info = lang_map[t]
        b['primaryLanguage'] = info['lang']
        b['tags'] = info['tags']
        if 'metadata' in b and isinstance(b['metadata'], dict):
            b['metadata']['language'] = info['lang']
            b['metadata']['subject'] = info['tags']
        print(f"Updated library.json for {t} -> lang: {info['lang']}")

with open(lib_path, 'w', encoding='utf-8') as f:
    json.dump(lib, f, indent=2)

print('library.json languages updated.')

# 2. Update physical EPUBs and prune redundant opening titlepage/cover pages
def prune_redundant_opening_covers(epub_path):
    print(f"Processing {os.path.basename(epub_path)}...")
    with open(epub_path, 'rb') as f:
        in_bytes = f.read()
        
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(in_bytes), 'r') as zin, zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zout:
        if 'mimetype' in zin.namelist():
            zout.writestr('mimetype', zin.read('mimetype'), compress_type=zipfile.ZIP_STORED)
            
        opf_name = [n for n in zin.namelist() if n.endswith('.opf')][0]
        opf_text = zin.read(opf_name).decode('utf-8', errors='ignore')
        
        # Check manifest items for redundant old titlepage
        # Identify titlepage.xhtml or 1/titlepage.xhtml that only wraps old cover
        prune_ids = set()
        for item in re.findall(r'<item[^>]+id="([^"]+)"[^>]+href="([^"]+)"', opf_text):
            iid, href = item
            if 'titlepage' in href.lower() and iid != 'cover-page':
                prune_ids.add(iid)
                
        # Remove from spine
        for pid in prune_ids:
            opf_text = re.sub(rf'<itemref[^>]+idref="{pid}"[^>]*\s*/?>', '', opf_text)
            opf_text = re.sub(rf'<opf:itemref[^>]+idref="{pid}"[^>]*\s*/?>', '', opf_text)
            print(f"  Pruned spine itemref: {pid}")
            
        for item in zin.infolist():
            fn = item.filename
            if fn == 'mimetype' or fn == opf_name:
                continue
            zout.writestr(item, zin.read(fn))
            
        zout.writestr(opf_name, opf_text.encode('utf-8'))
        
    buf.seek(0)
    with zipfile.ZipFile(buf, 'r') as tz:
        assert tz.testzip() is None
        print(f"  Repacked clean EPUB valid!")
        
    with open(epub_path, 'wb') as f:
        f.write(buf.getvalue())

# Run prune on Hindi Epics
for author in ['Kalidasa', 'C. Rajagopalachari', 'Valmiki', 'Veda Vyasa', 'Vishnu Sharma']:
    author_dir = os.path.join(r'C:\Users\user\Downloads\E-Book Collection\Hindi Epics', author)
    for f in os.listdir(author_dir):
        if f.endswith('.epub'):
            prune_redundant_opening_covers(os.path.join(author_dir, f))
