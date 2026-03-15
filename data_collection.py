
import requests
from bs4 import BeautifulSoup
import pandas as pd
import time
import re
import json
import os
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager

# CONFIGURATION

BASE_URL  = "https://www.handbook.fca.org.uk/handbook/COBS/"
ROOT_URL  = "https://www.handbook.fca.org.uk"
HEADERS   = {"User-Agent": "Mozilla/5.0 (Research Bot; academic use only)"}
CRAWL_DELAY = 1.5          # seconds between requests (polite crawling)
MIN_WORD_COUNT = 50        # discard nav/stub pages below this

RAW_DIR       = "data/raw"
PROCESSED_DIR = "data/processed"

os.makedirs(RAW_DIR, exist_ok=True)
os.makedirs(PROCESSED_DIR, exist_ok=True)


# STEP 1: DISCOVER CHAPTER LINKS (Direct URL Construction)
def get_chapter_links(base_url):

    print(f"[INFO] Generating COBS chapter URLs from base: {base_url}")
    
    chapter_links = []
    
    # Main chapters: COBS 1 through COBS 23
    for chapter_num in range(1, 24):
        chapter_links.append(f"/handbook/COBS/{chapter_num}/")
    
    # Special chapters (found through manual inspection of FCA Handbook)
    # These may include: Transitional Provisions (TP), Schedules (Sch), Annexes
    special_chapters = []  # Add these if needed: ['TP1', 'Sch1', etc.]
    
    for special in special_chapters:
        chapter_links.append(f"/handbook/COBS/{special}/")
    
    print(f"[INFO] Generated {len(chapter_links)} COBS chapter URLs")
    print(f"[DEBUG] Sample URLs:")
    for link in chapter_links[:5]:
        print(f"  - {link}")
    
    return chapter_links


# STEP 1B: EXTRACT INDIVIDUAL PROVISIONS FROM A CHAPTER
def extract_provisions_from_chapter(chapter_url):
    """
    Scrape a chapter page and parse individual provisions from the rendered content.
    Returns a list of provision dictionaries.
    """
    from selenium import webdriver
    from selenium.webdriver.chrome.service import Service
    from selenium.webdriver.chrome.options import Options
    from webdriver_manager.chrome import ChromeDriverManager
    
    try:
        # Set up Selenium
        chrome_options = Options()
        chrome_options.add_argument("--headless")
        chrome_options.add_argument("--no-sandbox")
        chrome_options.add_argument("--disable-dev-shm-usage")
        chrome_options.add_argument("--disable-gpu")
        
        service = Service(ChromeDriverManager().install())
        driver = webdriver.Chrome(service=service, options=chrome_options)
        
        # Load the chapter page
        full_url = ROOT_URL + chapter_url
        driver.get(full_url)
        time.sleep(3)  # Wait for JavaScript to render
        
        # Get the page source and parse it
        html = driver.page_source
        driver.quit()
        
        soup = BeautifulSoup(html, "lxml")
        
        # Get chapter info
        chapter_title = soup.find("h1")
        chapter_title_text = chapter_title.get_text(strip=True) if chapter_title else ""
        
        # Find all provision blocks
        # Pattern: COBS X.Y.Z followed by date and type (R/G/E/P)
        # Example: "COBS 1.1.1 23/10/2025 R"
        provisions = []
        
        # Strategy: Find all text that matches provision pattern
        provision_pattern = re.compile(r'COBS\s+(\d+)\.(\d+)\.(\d+[A-Z]*)\s+(\d{2}/\d{2}/\d{4})\s+([RGEP])\b')
        
        # Get the main content area
        content = (
            soup.find("div", class_="handbook-content")
            or soup.find("div", id="content")
            or soup.find("main")
            or soup.find("article")
        )
        
        if not content:
            print(f"  [WARN] No content area found in {chapter_url}")
            return []
        
        # Get all text
        full_text = content.get_text(separator="\n", strip=True)
        
        # Split by provision headers to extract individual provisions
        matches = list(provision_pattern.finditer(full_text))
        
        for i, match in enumerate(matches):
            provision_ref = f"COBS {match.group(1)}.{match.group(2)}.{match.group(3)}"
            provision_date = match.group(4)
            provision_type_code = match.group(5)
            
            # Map type code to full name
            type_map = {
                "R": "Rule",
                "G": "Guidance",
                "E": "Evidential Provision",
                "P": "Policy Statement"
            }
            provision_type = type_map.get(provision_type_code, "Unknown")
            
            # Extract text from this provision to the next one (or end)
            start_pos = match.end()
            end_pos = matches[i + 1].start() if i + 1 < len(matches) else len(full_text)
            provision_text = full_text[start_pos:end_pos].strip()
            
            # Only include if it has substantial content
            if len(provision_text.split()) >= 10:  # At least 10 words
                provisions.append({
                    "ref": provision_ref,
                    "date": provision_date,
                    "type": provision_type,
                    "type_code": provision_type_code,
                    "text": provision_text,
                    "chapter_url": chapter_url,
                    "full_url": full_url
                })
        
        print(f"  [INFO] Extracted {len(provisions)} provisions from {chapter_url}")
        return provisions
        
    except Exception as e:
        print(f"  [WARN] Failed to extract provisions from {chapter_url}: {e}")
        import traceback
        traceback.print_exc()
        return []


# STEP 2: INFER DOCUMENT TYPE FROM TITLE/SUFFIX
def infer_doc_type(title, text):
    """
    Infer FCA document type from notation suffix and language cues.
    FCA suffixes: R = Rule, G = Guidance, E = Evidential, P = Policy
    """
    # Try notation suffix first (most reliable)
    if re.search(r"\bCOBS\s+\d+[\.\d]*R\b", title or ""):
        return "Rule"
    if re.search(r"\bCOBS\s+\d+[\.\d]*G\b", title or ""):
        return "Guidance"
    if re.search(r"\bCOBS\s+\d+[\.\d]*E\b", title or ""):
        return "Evidential Provision"
    if re.search(r"\bCOBS\s+\d+[\.\d]*P\b", title or ""):
        return "Policy Statement"

    # Fallback: language cues in body text
    text_lower = (text or "").lower()
    if re.search(r"\b(must|shall|is required to|is prohibited)\b", text_lower):
        return "Rule"
    if re.search(r"\b(should|may|is likely|tends to show)\b", text_lower):
        return "Guidance"

    return "Unknown"

# STEP 3: SCRAPE A SINGLE DOCUMENT PAGE
def scrape_document(relative_url):
    """Fetch and parse a single FCA COBS document page using Selenium."""
    full_url = ROOT_URL + relative_url
    
    # Use Selenium for JavaScript-rendered pages
    html = scrape_with_selenium(full_url)
    if html is None:
        return None
    
    soup = BeautifulSoup(html, "lxml")

    # Extract title
    title_tag = soup.find("h1") or soup.find("h2")
    title = title_tag.get_text(strip=True) if title_tag else ""

    # Extract main content (try known FCA content containers)
    content = (
        soup.find("div", class_="handbook-content")
        or soup.find("div", id="content")
        or soup.find("main")
        or soup.find("article")
    )
    raw_text = content.get_text(separator=" ", strip=True) if content else soup.get_text(separator=" ", strip=True)

    doc_type = infer_doc_type(title, raw_text)

    return {
        "url":      full_url,
        "title":    title,
        "raw_text": raw_text,
        "type":     doc_type,
    }


# STEP 4: CLEAN AND NORMALISE TEXT
def clean_text(text):
    """Remove boilerplate, excess whitespace, and noise from scraped text."""
    if not text:
        return ""

    # Remove FCA navigation boilerplate
    text = re.sub(
        r"Skip to (main )?content.*?You are here",
        "", text, flags=re.DOTALL | re.IGNORECASE
    )
    # Remove URLs
    text = re.sub(r"https?://\S+", "", text)
    # Collapse whitespace
    text = re.sub(r"\s+", " ", text).strip()
    # Remove repeated punctuation/dividers
    text = re.sub(r"[-_=]{3,}", "", text)
    # Remove non-ASCII characters (keep standard punctuation)
    text = re.sub(r"[^\x00-\x7F]+", " ", text)

    return text.strip()


# STEP 5: EXTRACT CITATION REFERENCES
def extract_citations(text, doc_id):
    """
    Extract all COBS citation references from a document.
    Returns a list of (source_doc, target_ref, relation_type) tuples.
    """
    CITATION_RE = re.compile(
        r"COBS\s+(\d+)\.(\d+)\.(\d+)([RGEP])?",
        re.IGNORECASE
    )
    AMEND_RE = re.compile(
        r"(amend(s|ed|ing)?|modif(ies|ied|ying)|replac(es|ed|ing)|insert(s|ed|ing)?)",
        re.IGNORECASE
    )

    relations = []
    for match in CITATION_RE.finditer(text):
        target_ref = match.group(0).strip()
        preceding  = text[max(0, match.start() - 60): match.start()]
        relation   = "amends" if AMEND_RE.search(preceding) else "cites"

        relations.append({
            "source_doc":  doc_id,
            "target_ref":  target_ref,
            "relation":    relation,
            "char_offset": match.start(),
        })
    return relations


# STEP 6: QUALITY CHECK & CORPUS STATS
def corpus_stats(df):
    """Print corpus quality statistics."""
    print("\n========== CORPUS STATISTICS ==========")
    print(f"Total documents collected : {len(df)}")
    
    # Check if DataFrame is empty
    if len(df) == 0:
        print("[WARN] No documents were collected. Please check:")
        print("  - Network connectivity")
        print("  - Website accessibility")
        print("  - MIN_WORD_COUNT threshold (currently: {})".format(MIN_WORD_COUNT))
        print("========================================\n")
        return
    
    print(f"Duplicates (by text)      : {df.duplicated('clean_text').sum()}")
    print(f"Avg word count            : {df['word_count'].mean():.0f}")
    print(f"Min word count            : {df['word_count'].min()}")
    print(f"Max word count            : {df['word_count'].max()}")
    print("\nDocument type distribution:")
    print(df["type"].value_counts().to_string())
    cit_count = df["clean_text"].str.count(r"COBS \d+\.\d+").sum()
    print(f"\nTotal COBS citations found: {int(cit_count)}")
    print("========================================\n")


# STEP 7: SELENIUM METHOD FOR INDIVIDUAL PAGES
def scrape_with_selenium(url):
    """
    Use Selenium to scrape individual JavaScript-rendered pages.
    Requires: pip install selenium webdriver-manager
    """
    try:
        opts = Options()
        opts.add_argument("--headless")
        opts.add_argument("--no-sandbox")
        opts.add_argument("--disable-dev-shm-usage")
        opts.add_argument("--disable-gpu")
        opts.add_argument(f"user-agent={HEADERS['User-Agent']}")

        service = Service(ChromeDriverManager().install())
        driver = webdriver.Chrome(service=service, options=opts)
        driver.get(url)
        
        # Wait for content to load
        WebDriverWait(driver, 15).until(
            EC.presence_of_element_located((By.TAG_NAME, "body"))
        )
        time.sleep(2)   # Wait for JS to render
        
        html = driver.page_source
        driver.quit()
        return html
    except Exception as e:
        print(f"[WARN] Selenium failed for {url}: {e}")
        return None


# MAIN RUNNER
def run_collection():
    print("=" * 50)
    print("  FCA COBS Data Collection Pipeline")
    print("  (Provision-Level Scraping)")
    print("=" * 50)

    # --- 1. Discover all chapter links ---
    chapter_links = get_chapter_links(BASE_URL)
    
    if not chapter_links:
        print("[ERROR] No chapter links found. The website structure may have changed.")
        print("Please verify the BASE_URL is accessible and the page structure.")
        return pd.DataFrame(), pd.DataFrame()

    # --- 2. Extract all provisions from chapters ---
    print("\n[PHASE 1] Extracting individual provisions from chapters...")
    all_provisions = []
    
    for i, chapter_link in enumerate(chapter_links, 1):
        print(f"[{i}/{len(chapter_links)}] Processing chapter: {chapter_link}")
        provisions = extract_provisions_from_chapter(chapter_link)
        all_provisions.extend(provisions)
        time.sleep(CRAWL_DELAY)  # Polite crawl delay
    
    print(f"\n[INFO] Total provisions extracted: {len(all_provisions)}")
    
    if len(all_provisions) == 0:
        print("[ERROR] No provisions found. The extraction method may need adjustment.")
        return pd.DataFrame(), pd.DataFrame()

    # --- 3. Build corpus from extracted provisions ---
    print("\n[PHASE 2] Building corpus from extracted provisions...")
    records = []
    all_citations = []
    
    skipped_count = 0

    for i, prov in enumerate(all_provisions, 1):
        if i % 50 == 0:  # Progress update every 50 provisions
            print(f"[PROGRESS] Processed {i}/{len(all_provisions)} provisions...")
        
        # Clean the text
        clean = clean_text(prov["text"])
        word_count = len(clean.split())

        # Skip very short provisions
        if word_count < MIN_WORD_COUNT:
            skipped_count += 1
            continue

        doc_id = f"COBS_{i:04d}"
        record = {
            "doc_id":     doc_id,
            "url":        prov["full_url"],
            "title":      prov["ref"],
            "clean_text": clean,
            "type":       prov["type"],
            "word_count": word_count,
            "provision_ref": prov["ref"],
            "provision_date": prov["date"],
            "type_code": prov["type_code"]
        }
        records.append(record)

        # Extract citations from this provision
        citations = extract_citations(clean, doc_id)
        all_citations.extend(citations)

        # Save individual text file
        safe_name = re.sub(r"[^\w]", "_", prov["ref"]) + ".txt"
        with open(os.path.join(PROCESSED_DIR, safe_name), "w", encoding="utf-8") as f:
            f.write(f"# {prov['ref']} ({prov['date']}) - {prov['type']}\n\n")
            f.write(clean)

    # --- 4. Build DataFrames ---
    df_corpus    = pd.DataFrame(records)
    df_citations = pd.DataFrame(all_citations)

    # --- 5. Remove duplicates ---
    df_corpus = df_corpus.drop_duplicates(subset="clean_text").reset_index(drop=True)

    # --- 6. Save outputs ---
    corpus_path   = os.path.join(RAW_DIR, "cobs_corpus.csv")
    citation_path = os.path.join(RAW_DIR, "cobs_citations.csv")
    json_path     = os.path.join(RAW_DIR, "cobs_corpus.json")

    df_corpus.to_csv(corpus_path, index=False, encoding="utf-8")
    df_citations.to_csv(citation_path, index=False, encoding="utf-8")
    df_corpus.to_json(json_path, orient="records", indent=2, force_ascii=False)

    print(f"\n[DONE] Corpus saved to      : {corpus_path}")
    print(f"[DONE] Citations saved to   : {citation_path}")
    print(f"[DONE] JSON backup saved to : {json_path}")
    
    # --- 7. Print collection summary ---
    print("\n========== COLLECTION SUMMARY ==========")
    print(f"Chapters scanned          : {len(chapter_links)}")
    print(f"Provisions extracted      : {len(all_provisions)}")
    print(f"Provisions collected      : {len(records)}")
    print(f"Skipped (too short)       : {skipped_count}")
    print("========================================")

    # --- 8. Print stats ---
    corpus_stats(df_corpus)

    return df_corpus, df_citations


# ─────────────────────────────────────────────
# ENTRY POINT
# ─────────────────────────────────────────────
if __name__ == "__main__":
    df_corpus, df_citations = run_collection()