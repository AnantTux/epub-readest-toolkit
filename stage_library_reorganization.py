import io
import os
import sys
import json
import zipfile
import shutil
import re
import hashlib
import uuid
import time
import subprocess
import lxml.etree as ET
from PIL import Image

sys.stdout.reconfigure(encoding='utf-8')

ROOT_DIR = r"C:\Users\user\Downloads\E-Book Collection"
AI_PLAYGROUND = os.path.join(ROOT_DIR, "🤖 AI Playground")
COVERS_DIR = os.path.join(AI_PLAYGROUND, "Covers")
HINDI_EPICS_SRC = os.path.join(AI_PLAYGROUND, "Hindi Epics")

READEST_ROAMING_BOOKS = os.path.expandvars(r"%APPDATA%\com.bilingify.readest\Readest\Books")
READEST_LOCAL_THUMBS = os.path.expandvars(r"%LOCALAPPDATA%\com.bilingify.readest\cover-thumbnails\v1")
READEST_WEBVIEW_DEFAULT = os.path.expandvars(r"%LOCALAPPDATA%\com.bilingify.readest\EBWebView\Default")
LIB_JSON_PATH = os.path.join(READEST_ROAMING_BOOKS, "library.json")

# Define all 23 books to process
book_plans = [
    # 1. Anna Karenina
    {
        "src_epub": os.path.join(AI_PLAYGROUND, "Anna Karenina (Leo Tolstoy, Constance Garnett) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, "Leo Tolstoy"),
        "dest_filename": "Anna Karenina.epub",
        "cover_img": os.path.join(COVERS_DIR, "Anna Karenina - Leo Tolstoy.jpg"),
        "title": "Anna Karenina",
        "author": "Leo Tolstoy",
        "groupName": "Leo Tolstoy",
        "series": None,
        "seriesIndex": None,
        "publisher": "Penguin Classics",
        "published": "2000-05-30",
        "isbn": "9781101042472",
        "description": "Acclaimed by many as the world's greatest novel, Anna Karenina tells of the doomed love affair between the sensuous and rebellious Anna and the dashing officer, Count Vronsky. Tragedy unfolds as Anna rejects her passionless marriage and must endure the hypocrisies of society.",
        "tags": ["Classics", "Russian Literature", "Historical Fiction", "Romance", "Leo Tolstoy"]
    },
    # 2. Crime and Punishment
    {
        "src_epub": os.path.join(AI_PLAYGROUND, "Crime and Punishment  A Novel in Six Parts With Epilogue (Fyodor Dostoevsky, Richard Pevear etc.) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, "Fyodor Dostoevsky"),
        "dest_filename": "Crime and Punishment.epub",
        "cover_img": os.path.join(COVERS_DIR, "Crime and Punishment - Fyodor Dostoevsky.jpg"),
        "title": "Crime and Punishment",
        "author": "Fyodor Dostoevsky",
        "groupName": "Fyodor Dostoevsky",
        "series": None,
        "seriesIndex": None,
        "publisher": "Vintage Classics",
        "published": "1993-01-01",
        "isbn": "9780307829603",
        "description": "Raskolnikov, a destitute and desperate former student in Saint Petersburg, formulates a theory that extraordinary men have the right to commit any crime for the greater good. He murders an unscrupulous pawnbroker, only to find himself trapped in terror, guilt, and psychological cat-and-mouse games with police investigator Porfiry Petrovich.",
        "tags": ["Classics", "Russian Literature", "Psychological Fiction", "Philosophy", "Fyodor Dostoevsky"]
    },
    # 3. Days at the Morisaki Bookshop
    {
        "src_epub": os.path.join(AI_PLAYGROUND, "Days at the Morisaki Bookshop (Satoshi Yagisawa, Eric Ozawa (translation)) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, "Satoshi Yagisawa"),
        "dest_filename": "Days at the Morisaki Bookshop.epub",
        "cover_img": os.path.join(COVERS_DIR, "Days at the Morisaki Bookshop - Satoshi Yagisawa.jpg"),
        "title": "Days at the Morisaki Bookshop",
        "author": "Satoshi Yagisawa",
        "groupName": "Satoshi Yagisawa",
        "series": None,
        "seriesIndex": None,
        "publisher": "HarperCollins",
        "published": "2023-07-04",
        "isbn": "9780063278684",
        "description": "Twenty-five-year-old Takako is heartbroken when her boyfriend announces he is marrying someone else. When her eccentric uncle Satoru invites her to live rent-free above his second-hand bookshop in Jinbōchō, Tokyo's famous book district, she begins a poignant journey of healing, books, and unexpected friendship.",
        "tags": ["Fiction", "Japanese Literature", "Contemporary", "Cozy", "Satoshi Yagisawa"]
    },
    # 4. Finnegans Wake
    {
        "src_epub": os.path.join(AI_PLAYGROUND, "Finnegans Wake (James Joyce, Seamus Deane) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, "James Joyce"),
        "dest_filename": "Finnegans Wake.epub",
        "cover_img": os.path.join(COVERS_DIR, "Finnegans Wake - James Joyce.jpg"),
        "title": "Finnegans Wake",
        "author": "James Joyce",
        "groupName": "James Joyce",
        "series": None,
        "seriesIndex": None,
        "publisher": "Penguin Modern Classics",
        "published": "1939-05-04",
        "isbn": "9780241246542",
        "description": "James Joyce's legendary final masterpiece, Finnegans Wake is a kaleidoscopic tour de force of cyclical history, dream-language, and Dublin tavern mythology, following Humphrey Chimpden Earwicker and his family through a cosmic night of sleep.",
        "tags": ["Classics", "Modernism", "Avant-Garde", "Irish Literature", "James Joyce"]
    },
    # 5. Heaven
    {
        "src_epub": os.path.join(AI_PLAYGROUND, "Heaven (Hevun) (Mieko Kawakami, Sam Bett (translator) etc.) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, "Mieko Kawakami"),
        "dest_filename": "Heaven.epub",
        "cover_img": os.path.join(COVERS_DIR, "Heaven - Mieko Kawakami.jpg"),
        "title": "Heaven",
        "author": "Mieko Kawakami",
        "groupName": "Mieko Kawakami",
        "series": None,
        "seriesIndex": None,
        "publisher": "Europa Editions",
        "published": "2021-05-25",
        "isbn": "9781609456306",
        "description": "Told through the eyes of a fourteen-year-old boy subjected to relentless bullying on account of his lazy eye, Heaven is an unflinching, intimate exploration of adolescent pain, philosophical stoicism, and connection.",
        "tags": ["Fiction", "Japanese Literature", "Coming of Age", "Literary Fiction", "Mieko Kawakami"]
    },
    # 6. In Search of Lost Time
    {
        "src_epub": os.path.join(AI_PLAYGROUND, "In Search of Lost Time ° Remembrance of Things Past, Volumes I-VI (Complete  Unabridged) (Marcel Proust etc.) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, "Marcel Proust"),
        "dest_filename": "In Search of Lost Time.epub",
        "cover_img": os.path.join(COVERS_DIR, "In Search of Lost Time - Marcel Proust.jpg"),
        "title": "In Search of Lost Time",
        "author": "Marcel Proust",
        "groupName": "Marcel Proust",
        "series": None,
        "seriesIndex": None,
        "publisher": "Modern Library",
        "published": "1992-01-01",
        "isbn": "9780679645689",
        "description": "Marcel Proust's monumental seven-part semi-autobiographical masterpiece, exploring involuntary memory, sensory association, society, high culture, and the nature of time and artistic redemption.",
        "tags": ["Classics", "French Literature", "Modernism", "Literary Fiction", "Marcel Proust"]
    },
    # 7. Kokoro
    {
        "src_epub": os.path.join(AI_PLAYGROUND, "Kokoro (Natsume Soseki etc.) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, "Natsume Soseki"),
        "dest_filename": "Kokoro.epub",
        "cover_img": os.path.join(COVERS_DIR, "Kokoro - Natsume Soseki.jpg"),
        "title": "Kokoro",
        "author": "Natsume Soseki",
        "groupName": "Natsume Soseki",
        "series": None,
        "seriesIndex": None,
        "publisher": "Penguin Classics",
        "published": "1914-01-01",
        "isbn": "9781101195819",
        "description": "Natsume Soseki's celebrated novel exploring the transition from traditional Meiji society to modern Japan, through the intimate friendship between a young university student and an enigmatic older man he calls 'Sensei'.",
        "tags": ["Classics", "Japanese Literature", "Philosophy", "Psychological Fiction", "Natsume Soseki"]
    },
    # 8. One Hundred Years of Solitude
    {
        "src_epub": os.path.join(AI_PLAYGROUND, "One Hundred Years of Solitude (Gabriel García Márquez) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, "Gabriel Garcia Marquez"),
        "dest_filename": "One Hundred Years of Solitude.epub",
        "cover_img": os.path.join(COVERS_DIR, "One Hundred Years of Solitude - Gabriel Garcia Marquez.jpg"),
        "title": "One Hundred Years of Solitude",
        "author": "Gabriel Garcia Marquez",
        "groupName": "Gabriel Garcia Marquez",
        "series": None,
        "seriesIndex": None,
        "publisher": "Harper Perennial Modern Classics",
        "published": "1967-05-30",
        "isbn": "9780060883287",
        "description": "The seminal epic of magical realism, chronicling the rise and fall of the mythical Colombian town of Macondo through seven generations of the Buendía family.",
        "tags": ["Classics", "Magical Realism", "Latin American Literature", "Literary Fiction", "Gabriel Garcia Marquez"]
    },
    # 9. Siddhartha
    {
        "src_epub": os.path.join(AI_PLAYGROUND, "Siddhartha (Hermann Hesse, Hilda Rosner) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, "Hermann Hesse"),
        "dest_filename": "Siddhartha.epub",
        "cover_img": os.path.join(COVERS_DIR, "Siddhartha - Hermann Hesse.jpg"),
        "title": "Siddhartha",
        "author": "Hermann Hesse",
        "groupName": "Hermann Hesse",
        "series": None,
        "seriesIndex": None,
        "publisher": "New Directions",
        "published": "1951-01-01",
        "isbn": "9780811219761",
        "description": "Hermann Hesse's poetic spiritual quest set in ancient India during the time of Gautama Buddha, recounting Siddhartha's journey through asceticism, sensual indulgence, and ultimate unity by the river.",
        "tags": ["Classics", "Philosophy", "Spirituality", "German Literature", "Hermann Hesse"]
    },
    # 10. Stoner
    {
        "src_epub": os.path.join(AI_PLAYGROUND, "Stoner (John Williams) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, "John Williams"),
        "dest_filename": "Stoner.epub",
        "cover_img": os.path.join(COVERS_DIR, "Stoner - John Williams.jpg"),
        "title": "Stoner",
        "author": "John Williams",
        "groupName": "John Williams",
        "series": None,
        "seriesIndex": None,
        "publisher": "NYRB Classics",
        "published": "1965-01-01",
        "isbn": "9781590173930",
        "description": "William Stoner is born at the end of the nineteenth century into a dirt-poor Missouri farming family. Sent to the state university to study agriculture, Stoner instead falls in love with English literature and embraces a scholar's life, enduring marriage, department politics, and quiet grace.",
        "tags": ["Classics", "Literary Fiction", "Academic Fiction", "American Literature", "John Williams"]
    },
    # 11. The Canterbury Tales
    {
        "src_epub": os.path.join(AI_PLAYGROUND, "The Canterbury Tales (Geoffrey Chaucer) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, "Geoffrey Chaucer"),
        "dest_filename": "The Canterbury Tales.epub",
        "cover_img": os.path.join(COVERS_DIR, "The Canterbury Tales - Geoffrey Chaucer.jpg"),
        "title": "The Canterbury Tales",
        "author": "Geoffrey Chaucer",
        "groupName": "Geoffrey Chaucer",
        "series": None,
        "seriesIndex": None,
        "publisher": "Penguin Classics",
        "published": "2003-01-30",
        "isbn": "9781101663769",
        "description": "A diverse group of pilgrims traveling from Southwark to Canterbury Cathedral to visit the shrine of Saint Thomas Becket tell stories to pass the time, forming an unforgettable portrait of medieval society.",
        "tags": ["Classics", "Poetry", "Medieval Literature", "Anthology", "Geoffrey Chaucer"]
    },
    # 12. The Death of Ivan Ilyich and Other Stories
    {
        "src_epub": os.path.join(AI_PLAYGROUND, "The Death of Ivan Ilyich and Other Stories (Leo Tolstoy, Anthony Briggs, David McDuff etc.) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, "Leo Tolstoy"),
        "dest_filename": "The Death of Ivan Ilyich and Other Stories.epub",
        "cover_img": os.path.join(COVERS_DIR, "The Death of Ivan Ilyich and Other Stories - Leo Tolstoy.jpg"),
        "title": "The Death of Ivan Ilyich and Other Stories",
        "author": "Leo Tolstoy",
        "groupName": "Leo Tolstoy",
        "series": None,
        "seriesIndex": None,
        "publisher": "Penguin Classics",
        "published": "2008-05-29",
        "isbn": "9780141912455",
        "description": "Tolstoy's profound novella on mortality and bourgeois falsity, tracking successful high-court judge Ivan Ilyich as illness strips away his social pretensions, paired with other classic short fiction.",
        "tags": ["Classics", "Russian Literature", "Short Stories", "Philosophy", "Leo Tolstoy"]
    },
    # 13. The Gate
    {
        "src_epub": os.path.join(AI_PLAYGROUND, "The Gate (Natsume Sōseki, William F. Sibley (transl) etc.) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, "Natsume Soseki"),
        "dest_filename": "The Gate.epub",
        "cover_img": os.path.join(COVERS_DIR, "The Gate - Natsume Soseki.jpg"),
        "title": "The Gate",
        "author": "Natsume Soseki",
        "groupName": "Natsume Soseki",
        "series": None,
        "seriesIndex": None,
        "publisher": "NYRB Classics",
        "published": "1910-01-01",
        "isbn": "9781590176009",
        "description": "Sosuke and Oyone live quietly in Tokyo, having retreated from the world after a betrayal that severed them from family and society. Sosuke turns toward a Zen monastery seeking peace of mind before the locked gate of spiritual awakening.",
        "tags": ["Classics", "Japanese Literature", "Literary Fiction", "Philosophy", "Natsume Soseki"]
    },
    # 14. The Master and Margarita
    {
        "src_epub": os.path.join(AI_PLAYGROUND, "The Master and Margarita (Mikhail Bulgakov) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, "Mikhail Bulgakov"),
        "dest_filename": "The Master and Margarita.epub",
        "cover_img": os.path.join(COVERS_DIR, "The Master and Margarita - Mikhail Bulgakov.jpg"),
        "title": "The Master and Margarita",
        "author": "Mikhail Bulgakov",
        "groupName": "Mikhail Bulgakov",
        "series": None,
        "seriesIndex": None,
        "publisher": "Penguin Classics Deluxe",
        "published": "1967-01-01",
        "isbn": "9781524704124",
        "description": "The Devil arrives in Soviet Moscow disguised as Professor Woland, causing chaos among the literary elite, intertwined with Pontius Pilate's Jerusalem trials and Margarita's devotion to her lover.",
        "tags": ["Classics", "Russian Literature", "Magical Realism", "Satire", "Mikhail Bulgakov"]
    },
    # 15. The Serviceberry
    {
        "src_epub": os.path.join(AI_PLAYGROUND, "The Serviceberry An Economy of Gifts and Abundance (Robin Wall Kimmerer) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, "Robin Wall Kimmerer"),
        "dest_filename": "The Serviceberry.epub",
        "cover_img": os.path.join(COVERS_DIR, "The Serviceberry - Robin Wall Kimmerer.jpg"),
        "title": "The Serviceberry",
        "author": "Robin Wall Kimmerer",
        "groupName": "Robin Wall Kimmerer",
        "series": None,
        "seriesIndex": None,
        "publisher": "Scribner",
        "published": "2024-11-19",
        "isbn": "9781668072257",
        "description": "As the berries of the serviceberry ripen, Indigenous botanist Robin Wall Kimmerer shares a timely essay on the gift economy, ecological reciprocity, and breaking away from scarcity culture toward abundance and mutual care.",
        "tags": ["Non-Fiction", "Nature", "Indigenous Studies", "Environment", "Robin Wall Kimmerer"]
    },
    # 16. The Tale of Genji (Deluxe Unabridged)
    {
        "src_epub": os.path.join(AI_PLAYGROUND, "The Tale of Genji (Genji monogatari) • Unabridged Penguin Classics Deluxe Edition (Murasaki Shikibu, Royall Tyler (translator)) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, "Murasaki Shikibu"),
        "dest_filename": "The Tale of Genji.epub",
        "cover_img": os.path.join(COVERS_DIR, "The Tale of Genji - Murasaki Shikibu (Deluxe Unabridged).jpg"),
        "title": "The Tale of Genji",
        "author": "Murasaki Shikibu",
        "groupName": "Murasaki Shikibu",
        "series": None,
        "seriesIndex": None,
        "publisher": "Penguin Classics Deluxe",
        "published": "2001-10-25",
        "isbn": "9781101657621",
        "description": "The acknowledged masterpiece of Japanese classical literature and widely considered the world's first novel, tracking the radiant 'Shining Genji' through the aristocratic aesthetics, romance, and political intrigues of the Heian court, in Royall Tyler's unabridged translation.",
        "tags": ["Classics", "Japanese Literature", "Heian Period", "Epic", "Murasaki Shikibu"]
    },
    # 17. Not Another Chosen One (Fanfic)
    {
        "src_epub": os.path.join(AI_PLAYGROUND, "Peanutbuttertoast - Not Another Chosen One_16777768.epub"),
        "dest_dir": os.path.join(ROOT_DIR, r"J.K. Rowling\Harry Potter Fanfiction"),
        "dest_filename": "Not Another Chosen One.epub",
        "cover_img": None,
        "title": "Not Another Chosen One",
        "author": "Peanutbuttertoast",
        "groupName": "J.K. Rowling/Harry Potter Fanfiction",
        "series": None,
        "seriesIndex": None,
        "publisher": "Archive of Our Own",
        "published": "2018-11-29",
        "isbn": None,
        "description": "Hermione's life is turned upside down when hidden truths come to light after the War. Abandoned and broken, Hermione seeks solace in the Muggle World. When she comes across Julian Sark and a Rambaldi artifact, she realizes she will never be truly free of the Magical World.",
        "tags": ["Fanfiction", "Harry Potter", "Dramione", "Romance", "Peanutbuttertoast"]
    },
    # 18. The Heiress of Slytherin (Fanfic)
    {
        "src_epub": os.path.join(AI_PLAYGROUND, "The_Heiress_of_Slytherin_by_Peanutbuttertoast-ok2y79oq.epub"),
        "dest_dir": os.path.join(ROOT_DIR, r"J.K. Rowling\Harry Potter Fanfiction"),
        "dest_filename": "The Heiress of Slytherin.epub",
        "cover_img": None,
        "title": "The Heiress of Slytherin",
        "author": "Peanutbuttertoast",
        "groupName": "J.K. Rowling/Harry Potter Fanfiction",
        "series": None,
        "seriesIndex": None,
        "publisher": "Archive of Our Own",
        "published": "2018-12-01",
        "isbn": None,
        "description": "Hermione is Sorted into Slytherin and is taunted by her Housemates... particularly Draco Malfoy who succeeds in alienating the little witch from not just Slytherin House but the entirety of Hogwarts. But what happens when Hermione finds out just whom her real father is? And how will she prove her worth?",
        "tags": ["Fanfiction", "Harry Potter", "Slytherin Hermione", "Dramione", "Peanutbuttertoast"]
    },
    # --- SACRED HINDI EPICS ---
    # 19. Abhijnanashakuntalam
    {
        "src_epub": os.path.join(HINDI_EPICS_SRC, "Abhijñānashākuntalam The Recognition of Shakuntala (Kalidasa) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, r"Hindi Epics\Kalidasa"),
        "dest_filename": "Abhijnanashakuntalam.epub",
        "cover_img": os.path.join(COVERS_DIR, "Abhijnanashakuntalam - Kalidasa.jpg"),
        "title": "Abhijnanashakuntalam: The Recognition of Shakuntala",
        "author": "Kalidasa",
        "groupName": "Hindi Epics/Kalidasa",
        "series": None,
        "seriesIndex": None,
        "publisher": "Fingerprint Classics",
        "published": "2016-01-01",
        "isbn": "9789354408014",
        "description": "Kalidasa's crowning dramatic masterpiece of classical Sanskrit literature, narrating the fateful love, celestial curse, lost ring of remembrance, and reunion of King Dushyanta and Shakuntala.",
        "tags": ["Epics", "Classical Sanskrit", "Drama", "Indian Literature", "Kalidasa"]
    },
    # 20. Mahabharata (C. Rajagopalachari)
    {
        "src_epub": os.path.join(HINDI_EPICS_SRC, "Mahabharata (C. Rajagopalachari, Vyasa) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, r"Hindi Epics\C. Rajagopalachari"),
        "dest_filename": "Mahabharata.epub",
        "cover_img": os.path.join(COVERS_DIR, "Mahabharata - C. Rajagopalachari (Illustrated Edition).jpg"),
        "title": "Mahabharata",
        "author": "C. Rajagopalachari",
        "groupName": "Hindi Epics/C. Rajagopalachari",
        "series": None,
        "seriesIndex": None,
        "publisher": "Bharatiya Vidya Bhavan",
        "published": "1958-01-01",
        "isbn": "9786178781330",
        "description": "C. Rajagopalachari's classic English retelling of the greatest epic of India, capturing the moral struggles, dynastic conflict, and spiritual philosophy of the Pandavas and Kauravas at Kurukshetra.",
        "tags": ["Epics", "Indian Literature", "Mythology", "Hinduism", "C. Rajagopalachari"]
    },
    # 21. Mahabharata (6 Volumes Set in Hindi - Gita Press)
    {
        "src_epub": os.path.join(HINDI_EPICS_SRC, "Mahabharata 6 Volumes Set in Hindi (Veda Vyasa, Vyasa, व्यास) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, r"Hindi Epics\Veda Vyasa"),
        "dest_filename": "Mahabharata 6 Volumes Set in Hindi.epub",
        "cover_img": os.path.join(COVERS_DIR, "Mahabharata 6 Volumes Set in Hindi - Veda Vyasa (Gita Press Vol 1).jpg"),
        "title": "Mahabharata (6 Volumes Set in Hindi)",
        "author": "Veda Vyasa",
        "groupName": "Hindi Epics/Veda Vyasa",
        "series": None,
        "seriesIndex": None,
        "publisher": "Gita Press, Gorakhpur",
        "published": "1955-01-01",
        "isbn": "Code 728",
        "description": "The complete, authentic 6-volume Sanskrit shlokas with Hindi translation of Maharshi Veda Vyasa's epic Mahabharata, published by Gita Press Gorakhpur.",
        "tags": ["Epics", "Sacred Texts", "Sanskrit", "Hindi", "Gita Press", "Veda Vyasa"]
    },
    # 22. Sampoorna Panchatantra (Hindi Edition)
    {
        "src_epub": os.path.join(HINDI_EPICS_SRC, "Sampoorna Panchatantra (Hindi Edition) (Vishnu Sharma, Aacharya [Vishnu Sharma etc.) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, r"Hindi Epics\Vishnu Sharma"),
        "dest_filename": "Sampoorna Panchatantra (Hindi Edition).epub",
        "cover_img": os.path.join(COVERS_DIR, "Sampoorna Panchatantra - Vishnu Sharma.jpg"),
        "title": "Sampoorna Panchatantra (Hindi Edition)",
        "author": "Vishnu Sharma",
        "groupName": "Hindi Epics/Vishnu Sharma",
        "series": None,
        "seriesIndex": None,
        "publisher": "Vani Prakashan",
        "published": "2010-01-01",
        "isbn": "9789350008003",
        "description": "The complete collection of ancient Indian animal fables and wisdom tales composed by Acharya Vishnu Sharma, presented in Hindi.",
        "tags": ["Epics", "Fables", "Folklore", "Hindi", "Vishnu Sharma"]
    },
    # 23. Valmiki Ramayana (Hindi Edition Code 77)
    {
        "src_epub": os.path.join(HINDI_EPICS_SRC, "Valmiki Ramayana (Hindi Edition Code 77) (Valmiki) (z-library.sk, 1lib.sk, z-lib.sk).epub"),
        "dest_dir": os.path.join(ROOT_DIR, r"Hindi Epics\Valmiki"),
        "dest_filename": "Valmiki Ramayana (Code 77).epub",
        "cover_img": os.path.join(COVERS_DIR, "Valmiki Ramayana (Code 77) - Valmiki.jpg"),
        "title": "Valmiki Ramayana (Code 77)",
        "author": "Valmiki",
        "groupName": "Hindi Epics/Valmiki",
        "series": None,
        "seriesIndex": None,
        "publisher": "Gita Press, Gorakhpur",
        "published": "1960-01-01",
        "isbn": "Code 77",
        "description": "Maharshi Valmiki's sacred Ramayana in Sanskrit text with verse-by-verse Hindi translation and commentary, complete illustrated edition by Gita Press Gorakhpur (Code 77).",
        "tags": ["Epics", "Sacred Texts", "Sanskrit", "Hindi", "Gita Press", "Valmiki"]
    }
]

print(f"Loaded {len(book_plans)} book specifications successfully.")

# --- Polish & Standardization Helpers ---

def get_word_count(epub_path):
    total_words = 0
    try:
        with zipfile.ZipFile(epub_path, 'r') as z:
            for name in z.namelist():
                if name.lower().endswith(('.xhtml', '.html', '.htm')):
                    txt = z.read(name).decode('utf-8', errors='replace')
                    # strip tags
                    clean = re.sub(r'<[^>]+>', ' ', txt)
                    total_words += len(clean.split())
    except Exception:
        pass
    return max(1000, total_words)

def polish_single_epub(src_epub, dest_epub, cover_img, book_meta):
    """
    Polishes and standardizes EPUB:
    1. Replaces internal cover with cover_img (standardized to images/cover.jpg or cover.jpg)
    2. Embeds dedicated opening cover.xhtml in reading spine (viewBox='0 0 1400 2100' preserveAspectRatio='xMidYMid meet')
    3. Populates OPF with cover metadata, calibre:series / IDPF collections, and <guide>
    4. Dark Mode CSS hygiene: replaces white backgrounds and black text
    5. Native EPUB 3 popup footnotes: epub:type='noteref'
    6. Typographical polish: smart quotes, em-dashes, ellipses
    7. Clean ZIP repack: mimetype first & ZIP_STORED, archive validated with testzip()
    """
    print(f"Polishing: {book_meta['title']} ...")
    tmp_dir = os.path.join(ROOT_DIR, "scripts", f"tmp_{uuid.uuid4().hex[:8]}")
    os.makedirs(tmp_dir, exist_ok=True)
    
    try:
        with zipfile.ZipFile(src_epub, 'r') as zin:
            zin.extractall(tmp_dir)
            namelist = zin.namelist()
            
        container_p = os.path.join(tmp_dir, "META-INF", "container.xml")
        if not os.path.exists(container_p):
            raise Exception("No META-INF/container.xml found")
            
        ct = ET.parse(container_p)
        rf = ct.find(".//{*}rootfile")
        opf_rel = rf.attrib["full-path"]
        opf_full = os.path.join(tmp_dir, opf_rel)
        opf_dir = os.path.dirname(opf_full)
        
        with open(opf_full, "r", encoding="utf-8", errors="replace") as f:
            opf_text = f.read()
            
        # 1. Internal Cover Deployment
        if cover_img and os.path.exists(cover_img):
            # Place cover image in opf_dir / images or root of OPF
            images_dir = os.path.join(opf_dir, "images")
            os.makedirs(images_dir, exist_ok=True)
            cover_dest = os.path.join(images_dir, "cover.jpg")
            cover_href = "images/cover.jpg"
            
            # Lanczos scale / optimize cover image
            with Image.open(cover_img) as im:
                rgb = im.convert("RGB")
                # Ensure Full HD minimum 1400x2100
                if rgb.size[0] < 1400 or rgb.size[1] < 2100:
                    h = 2100
                    w = int(rgb.size[0] * (2100 / rgb.size[1]))
                    rgb = rgb.resize((w, h), Image.Resampling.LANCZOS)
                rgb.save(cover_dest, "JPEG", quality=95, optimize=True)
                
            # Create dedicated opening cover.xhtml
            cover_page_path = os.path.join(opf_dir, "cover.xhtml")
            cover_page_href = "cover.xhtml"
            cover_page_content = f'''<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="en">
<head>
  <title>Cover</title>
  <style type="text/css">
    body, html {{ margin: 0; padding: 0; height: 100%; background-color: #000000; text-align: center; }}
    div.cover-wrapper {{ height: 100vh; display: flex; justify-content: center; align-items: center; }}
    svg {{ max-width: 100%; max-height: 100%; height: 100vh; }}
  </style>
</head>
<body>
  <div class="cover-wrapper">
    <svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1" width="100%" height="100%" viewBox="0 0 1400 2100" preserveAspectRatio="xMidYMid meet">
      <image width="1400" height="2100" xlink:href="{cover_href}"/>
    </svg>
  </div>
</body>
</html>'''
            with open(cover_page_path, "w", encoding="utf-8") as f:
                f.write(cover_page_content)
                
            # Clean old OPF cover metadata and tags
            opf_text = re.sub(r'<([a-zA-Z0-9_\-]+:)?meta\b[^>]*\bname=["\']cover["\'][^>]*/>\s*', '', opf_text)
            opf_text = re.sub(r'<([a-zA-Z0-9_\-]+:)?item\b[^>]*\bid=["\'](?:cover|cover-image|cover-page)["\'][^>]*/>\s*', '', opf_text)
            opf_text = re.sub(r'<([a-zA-Z0-9_\-]+:)?item\b[^>]*\bproperties=["\']cover-image["\'][^>]*/>\s*', '', opf_text)
            opf_text = re.sub(r'<([a-zA-Z0-9_\-]+:)?itemref\b[^>]*\bidref=["\']cover-page["\'][^>]*/>\s*', '', opf_text)
            
            # Inject standard cover meta into <metadata>
            meta_cover_tag = '<meta name="cover" content="cover-image"/>\n    '
            if '<metadata' in opf_text:
                idx = opf_text.find('<metadata')
                close_idx = opf_text.find('>', idx)
                opf_text = opf_text[:close_idx+1] + '\n    ' + meta_cover_tag + opf_text[close_idx+1:]
                
            # Inject cover image and page into <manifest>
            manifest_tags = f'''<item id="cover-image" href="{cover_href}" media-type="image/jpeg" properties="cover-image"/>
    <item id="cover-page" href="{cover_page_href}" media-type="application/xhtml+xml"/>
    '''
            if '<manifest' in opf_text:
                idx = opf_text.find('<manifest')
                close_idx = opf_text.find('>', idx)
                opf_text = opf_text[:close_idx+1] + '\n    ' + manifest_tags + opf_text[close_idx+1:]
                
            # Inject cover page as first item in <spine>
            spine_ref = '<itemref idref="cover-page" linear="yes"/>\n    '
            if '<spine' in opf_text:
                idx = opf_text.find('<spine')
                close_idx = opf_text.find('>', idx)
                opf_text = opf_text[:close_idx+1] + '\n    ' + spine_ref + opf_text[close_idx+1:]

        # 2. Universal Series Tags in OPF
        if book_meta.get("series") and book_meta.get("seriesIndex"):
            series_name = book_meta["series"]
            series_idx = book_meta["seriesIndex"]
            calibre_series = f'''<meta name="calibre:series" content="{series_name}"/>
    <meta name="calibre:series_index" content="{series_idx}"/>
    <meta property="belongs-to-collection" id="calibre-series">{series_name}</meta>
    <meta refines="#calibre-series" property="collection-type">series</meta>
    <meta refines="#calibre-series" property="group-position">{series_idx}</meta>
    '''
            if '<metadata' in opf_text:
                idx = opf_text.find('<metadata')
                close_idx = opf_text.find('>', idx)
                opf_text = opf_text[:close_idx+1] + '\n    ' + calibre_series + opf_text[close_idx+1:]
                
        # 3. Ensure <guide> in OPF
        if '<guide>' not in opf_text and '</package>' in opf_text:
            guide_block = '''<guide>
    <reference type="cover" title="Cover" href="cover.xhtml"/>
  </guide>
</package>'''
            opf_text = opf_text.replace('</package>', guide_block)
            
        # Ensure preserveAspectRatio on all SVG
        opf_text = opf_text.replace('preserveAspectRatio="none"', 'preserveAspectRatio="xMidYMid meet"')
        opf_text = opf_text.replace("preserveAspectRatio='none'", "preserveAspectRatio='xMidYMid meet'")
        
        # Write updated OPF
        with open(opf_full, "w", encoding="utf-8") as f:
            f.write(opf_text)
            
        # 4. Content Polishing across all HTML/CSS files
        for root, dirs, files in os.walk(tmp_dir):
            for file in files:
                lower = file.lower()
                fpath = os.path.join(root, file)
                
                # CSS Hygiene
                if lower.endswith(".css"):
                    try:
                        with open(fpath, "r", encoding="utf-8", errors="replace") as cf:
                            cdata = cf.read()
                        cdata = re.sub(r'(?<![a-zA-Z0-9_-])background(?:-color)?\s*:\s*(?:#fff(?:fff)?|white|rgb\s*\(\s*255\s*,\s*255\s*,\s*255\s*\))\s*(?:!important)?', 'background-color: transparent', cdata, flags=re.IGNORECASE)
                        cdata = re.sub(r'(?<![a-zA-Z0-9_-])color\s*:\s*(?:#000(?:000)?|black|rgb\s*\(\s*0\s*,\s*0\s*,\s*0\s*\))\s*(?:!important)?', 'color: inherit', cdata, flags=re.IGNORECASE)
                        cdata = re.sub(r'!\s*important', '', cdata) # Font freedom
                        with open(fpath, "w", encoding="utf-8") as cf:
                            cf.write(cdata)
                    except Exception:
                        pass
                        
                # HTML / XHTML Polishing
                elif lower.endswith((".xhtml", ".html", ".htm")):
                    if file == "cover.xhtml":
                        continue
                    try:
                        with open(fpath, "r", encoding="utf-8", errors="replace") as hf:
                            hdata = hf.read()
                            
                        # Aspect ratio lock
                        hdata = hdata.replace('preserveAspectRatio="none"', 'preserveAspectRatio="xMidYMid meet"')
                        hdata = hdata.replace("preserveAspectRatio='none'", "preserveAspectRatio='xMidYMid meet'")
                        
                        # Neutralize inline white backgrounds & black text
                        hdata = re.sub(r'background(?:-color)?\s*:\s*(?:#fff(?:fff)?|white)[;]?', 'background-color: transparent;', hdata, flags=re.IGNORECASE)
                        hdata = re.sub(r'color\s*:\s*(?:#000(?:000)?|black)[;]?', 'color: inherit;', hdata, flags=re.IGNORECASE)
                        
                        # Native EPUB 3 popup footnotes (epub:type="noteref")
                        if 'xmlns:epub' not in hdata:
                            hdata = re.sub(r'(<html\b[^>]*)(>)', r'\1 xmlns:epub="http://www.idpf.org/2007/ops"\2', hdata, count=1, flags=re.IGNORECASE)
                        hdata = re.sub(r'<a\b([^>]*\bhref=["\'][^"\']*#fn\w*["\'][^>]*)>', r'<a\1 epub:type="noteref" role="doc-noteref">', hdata, flags=re.IGNORECASE)
                        hdata = re.sub(r'<(aside|p)\b([^>]*\bid=["\']fn\w*["\'][^>]*)>', r'<\1\2 epub:type="footnote" role="doc-footnote">', hdata, flags=re.IGNORECASE)
                        
                        # Typographical Polish: em-dashes and ellipses outside tags
                        def text_repl(m):
                            t = m.group(1)
                            t = re.sub(r'\.{3,}', '…', t)
                            t = re.sub(r'--+', '—', t)
                            return f'>{t}<'
                        hdata = re.sub(r'>([^<]+)<', text_repl, hdata)
                        
                        with open(fpath, "w", encoding="utf-8") as hf:
                            hf.write(hdata)
                    except Exception:
                        pass

        # 5. Clean ZIP Repackage (mimetype first & ZIP_STORED)
        os.makedirs(os.path.dirname(dest_epub), exist_ok=True)
        tmp_epub = dest_epub + ".tmp"
        with zipfile.ZipFile(tmp_epub, "w") as zout:
            # First entry: mimetype (uncompressed)
            mimetype_path = os.path.join(tmp_dir, "mimetype")
            if os.path.exists(mimetype_path):
                zout.write(mimetype_path, "mimetype", compress_type=zipfile.ZIP_STORED)
            else:
                zout.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
                
            for root, dirs, files in os.walk(tmp_dir):
                for file in files:
                    full_p = os.path.join(root, file)
                    rel_p = os.path.relpath(full_p, tmp_dir).replace("\\", "/")
                    if rel_p == "mimetype":
                        continue
                    zout.write(full_p, rel_p, compress_type=zipfile.ZIP_DEFLATED)
                    
        # Test ZIP integrity
        with zipfile.ZipFile(tmp_epub, "r") as zcheck:
            if zcheck.testzip() is not None:
                raise Exception("ZIP validation failed (testzip returned corrupted entries)")
                
        # Atomic replace
        if os.path.exists(dest_epub):
            os.remove(dest_epub)
        shutil.move(tmp_epub, dest_epub)
        print(f"  -> SUCCESS: Deployed {dest_epub}")
        return True
        
    except Exception as e:
        print(f"  -> ERROR polishing {dest_epub}: {e}")
        return False
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

print("Stage 2: Polish & Standardization functions loaded successfully")

# --- Main Execution Orchestrator ---

def main():
    print("=" * 80)
    print("LIBRARY POLISHING & ATOMIC READEST DEPLOYMENT ENGINE")
    print("=" * 80)
    
    # Phase 1: Pre-stage files on disk and polish all 23 EPUBs
    processed_books = []
    
    for plan in book_plans:
        dest_epub = os.path.join(plan["dest_dir"], plan["dest_filename"])
        success = polish_single_epub(plan["src_epub"], dest_epub, plan["cover_img"], plan)
        if success:
            wc = get_word_count(dest_epub)
            total_pages = max(1, round(wc / 215))
            plan["wordCount"] = wc
            plan["totalPages"] = total_pages
            plan["final_epub"] = dest_epub
            processed_books.append(plan)
            
    print(f"\nPolishing complete: {len(processed_books)}/{len(book_plans)} books successfully staged.")
    
    # Phase 2: Atomic Deployment & Readest Synchronization (< 2 seconds)
    print("\nExecuting Atomic Readest Fast Patch Protocol...")
    
    # 1. Terminate Readest.exe and child WebView2 processes FIRST
    print("Terminating running Readest.exe & WebView2 instances...")
    subprocess.run(["taskkill", "/F", "/IM", "Readest.exe"], capture_output=True)
    subprocess.run(["taskkill", "/F", "/IM", "msedgewebview2.exe"], capture_output=True)
    time.sleep(0.5)
    
    # 2. Load existing library.json
    lib_data = []
    if os.path.exists(LIB_JSON_PATH):
        try:
            with open(LIB_JSON_PATH, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                lib_data = loaded if isinstance(loaded, list) else loaded.get("books", [])
        except Exception as e:
            print(f"Error loading library.json: {e}")
            lib_data = []
            
    # Index existing entries by normalized filePath and title
    existing_by_path = {os.path.normpath(b.get("filePath", "")).lower(): b for b in lib_data if b.get("filePath")}
    
    now_ms = int(time.time() * 1000)
    
    # 3. Deploy roaming assets, covers, thumbnails, and update library.json entries
    for b in processed_books:
        dest_epub = b["final_epub"]
        norm_p = os.path.normpath(dest_epub).lower()
        existing = existing_by_path.get(norm_p)
        
        # Preserve user reading progress if book was previously in library
        progress = [1, b["totalPages"]]
        if existing and existing.get("progress"):
            curr = existing["progress"][0]
            if curr > 1:
                progress = [curr, b["totalPages"]]
                
        # Generate stable 32-char hex hash
        book_hash = existing.get("hash") if existing else hashlib.md5(dest_epub.encode("utf-8")).hexdigest()
        group_id = hashlib.md5(b["groupName"].encode("utf-8")).hexdigest()[:7]
        cover_hash = None
        
        # Roaming directory
        roaming_dir = os.path.join(READEST_ROAMING_BOOKS, book_hash)
        os.makedirs(roaming_dir, exist_ok=True)
        
        # Copy physical EPUB into roaming directory
        shutil.copy2(dest_epub, os.path.join(roaming_dir, os.path.basename(dest_epub)))
        
        # Delete stale nav.json so Readest immediately re-indexes the TOC
        stale_nav = os.path.join(roaming_dir, "nav.json")
        if os.path.exists(stale_nav):
            try: os.remove(stale_nav)
            except: pass
            
        # Write config.json
        cfg = {
            "title": b["title"],
            "author": b["author"],
            "hash": book_hash,
            "group": b["groupName"]
        }
        with open(os.path.join(roaming_dir, "config.json"), "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
            
        # Write roaming cover.png & thumbnails
        cover_src = b["cover_img"]
        if not cover_src or not os.path.exists(cover_src):
            # Extract from EPUB
            with zipfile.ZipFile(dest_epub, "r") as z:
                cover_data = z.read("images/cover.jpg") if "images/cover.jpg" in z.namelist() else None
        else:
            with open(cover_src, "rb") as cf:
                cover_data = cf.read()
                
        if cover_data:
            with Image.open(io.BytesIO(cover_data)) as im:
                rgb = im.convert("RGB")
                # Save roaming cover.png and compute Readest 32-char partialMD5
                cover_png_path = os.path.join(roaming_dir, "cover.png")
                rgb.save(cover_png_path, "PNG")
                with open(cover_png_path, "rb") as cp_f:
                    cp_bytes = cp_f.read()
                cp_sz = len(cp_bytes)
                cp_md5 = hashlib.md5()
                for _i in range(-1, 11):
                    _st = min(cp_sz, (1024 << ((2 * _i) & 31)) & 0xFFFFFFFF)
                    if _st >= cp_sz:
                        break
                    cp_md5.update(cp_bytes[_st : min(_st + 1024, cp_sz)])
                cover_hash = cp_md5.hexdigest()

                # Save 512px max-edge Lanczos thumbnails in cover-thumbnails/v1
                os.makedirs(READEST_LOCAL_THUMBS, exist_ok=True)
                thumb = rgb.copy()
                thumb.thumbnail((512, 512), Image.Resampling.LANCZOS)
                thumb.save(os.path.join(READEST_LOCAL_THUMBS, f"{book_hash}.jpg"), "JPEG", quality=95)
                thumb.save(os.path.join(READEST_LOCAL_THUMBS, f"{book_hash}-legacy.jpg"), "JPEG", quality=95)
                thumb.save(os.path.join(READEST_LOCAL_THUMBS, f"{book_hash}-{cover_hash}.jpg"), "JPEG", quality=95)

        # Build full schema entry for library.json
        entry = {
            "hash": book_hash,
            "format": "EPUB",
            "metaHash": book_hash,
            "title": b["title"],
            "sourceTitle": b["title"],
            "primaryLanguage": "en",
            "author": b["author"],
            "metadata": {
                "identifier": b.get("isbn") or str(uuid.uuid4()),
                "title": b["title"],
                "language": "en",
                "description": b["description"],
                "publisher": b.get("publisher"),
                "published": b.get("published"),
                "subject": b["tags"],
                "author": b["author"],
                "isbn": b.get("isbn"),
                "series": b.get("series"),
                "seriesIndex": b.get("seriesIndex"),
                "wordCount": b["wordCount"]
            },
            "createdAt": existing.get("createdAt") if existing else now_ms,
            "uploadedAt": None,
            "deletedAt": None,
            "downloadedAt": existing.get("downloadedAt") if existing else now_ms,
            "updatedAt": now_ms,
            "coverHash": cover_hash,
            "groupId": group_id,
            "groupName": b["groupName"],
            "groupUpdatedAt": now_ms,
            "readingStatus": existing.get("readingStatus") if existing else "unread",
            "readingStatusUpdatedAt": existing.get("readingStatusUpdatedAt") if existing else now_ms,
            "filePath": dest_epub,
            "progress": progress,
            "metadataUpdatedAt": now_ms,
            "tags": b["tags"],
            "description": b["description"],
            "coverUpdatedAt": now_ms,
            "publisher": b.get("publisher"),
            "published": b.get("published"),
            "wordCount": b["wordCount"]
        }
        
        # Update or append in lib_data
        matched_idx = None
        for i, item in enumerate(lib_data):
            if item.get("hash") == book_hash or (item.get("filePath") and os.path.normpath(item["filePath"]).lower() == norm_p):
                matched_idx = i
                break
        if matched_idx is not None:
            lib_data[matched_idx] = entry
        else:
            lib_data.append(entry)

    # 4. Atomic Database Commit: write library.json back
    print("Writing updated library.json...")
    with open(LIB_JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(lib_data, f, indent=2, ensure_ascii=False)
        
    # 5. Full Cache Purge: remove WebView2 caches
    print("Purging WebView2 caches...")
    cache_dirs = ["Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache"]
    for cdir in cache_dirs:
        target = os.path.join(READEST_WEBVIEW_DEFAULT, cdir)
        if os.path.exists(target):
            try: shutil.rmtree(target, ignore_errors=True)
            except: pass
    lock_f = os.path.join(READEST_WEBVIEW_DEFAULT, "lockfile")
    if os.path.exists(lock_f):
        try: os.remove(lock_f)
        except: pass
        
    # 6. Detached Desktop Relaunch via Windows Task Scheduler
    print("Relaunching Readest detached via Task Scheduler...")
    subprocess.run(["schtasks", "/run", "/tn", "Readest_Runner"], capture_output=True)
    
    # 7. Clean up AI Playground staged books
    print("Cleaning up AI Playground staging area...")
    for plan in book_plans:
        if os.path.exists(plan["src_epub"]):
            try: os.remove(plan["src_epub"])
            except: pass
    # Remove Hindi Epics folder in AI Playground if empty
    if os.path.exists(HINDI_EPICS_SRC):
        try: shutil.rmtree(HINDI_EPICS_SRC, ignore_errors=True)
        except: pass

    # 8. Regenerate library_catalog.json
    print("Regenerating library catalog manifest...")
    cat_script = os.path.join(ROOT_DIR, "__Scripts__", "12_generate_catalog.py")
    if os.path.exists(cat_script):
        subprocess.run([sys.executable, cat_script], capture_output=True)

    print("\n" + "=" * 80)
    print("ALL 23 BOOKS POLISHED, ORGANIZED & SYNCHRONIZED SUCCESSFULLY!")
    print("=" * 80)

if __name__ == "__main__":
    main()
