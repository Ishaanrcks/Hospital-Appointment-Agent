import re

# ── Drug name pronunciation lookup ────────
DRUG_NAMES = {
    "metoprolol"   : "meh-TOH-pro-lol",
    "metformin"    : "met-FOR-min",
    "lisinopril"   : "ly-SIN-oh-pril",
    "atorvastatin" : "ah-TOR-vah-stat-in",
    "amlodipine"   : "am-LOH-dih-peen",
    "omeprazole"   : "oh-MEP-rah-zole",
    "paracetamol"  : "para-SEET-a-mol",
    "amoxicillin"  : "ah-mox-ih-SIL-in",
}

# ── Month lookup for date conversion ──────
MONTHS = {
    "01":"January","02":"February","03":"March",
    "04":"April","05":"May","06":"June",
    "07":"July","08":"August","09":"September",
    "10":"October","11":"November","12":"December"
}

def digits_to_spoken(num_str):
    """Convert digit string to spoken groups.
    '004829' → 'zero zero four, eight two nine'"""
    digit_words = {
        '0':'zero','1':'one','2':'two','3':'three',
        '4':'four','5':'five','6':'six','7':'seven',
        '8':'eight','9':'nine'
    }
    spoken = [digit_words.get(d, d) for d in num_str]
    # Group into chunks of 3 for readability
    chunks = []
    for i in range(0, len(spoken), 3):
        chunks.append(' '.join(spoken[i:i+3]))
    return ', '.join(chunks)

def normalize_for_speech(text):
    """Rewrite text so Rime speaks it naturally."""

    # 1. Fix Dr. → Doctor
    text = re.sub(r'\bDr\.\s*', 'Doctor ', text)

    # 2. Fix dates — 03/03 → March third
    def replace_date(m):
        month = MONTHS.get(m.group(1), m.group(1))
        day   = int(m.group(2))
        suffixes = {1:'st',2:'nd',3:'rd'}
        suffix = suffixes.get(day if day < 20 else day%10, 'th')
        return f"{month} {day}{suffix}"
    text = re.sub(r'\b(\d{2})/(\d{2})\b', replace_date, text)

    # 3. Fix time — 9:00 AM → nine AM
    def replace_time(m):
        hour   = int(m.group(1))
        minute = int(m.group(2))
        period = m.group(3).upper()
        time_words = {
            1:'one',2:'two',3:'three',4:'four',5:'five',
            6:'six',7:'seven',8:'eight',9:'nine',10:'ten',
            11:'eleven',12:'twelve'
        }
        h = time_words.get(hour, str(hour))
        if minute == 0:
            return f"{h} {period}"
        return f"{h} {minute} {period}"
    text = re.sub(
        r'\b(\d{1,2}):(\d{2})\s*(AM|PM|am|pm)\b',
        replace_time, text
    )

    # 4. Fix MRN numbers — MRN 004829 → MRN zero zero four, eight two nine
    def replace_mrn(m):
        return f"M R N {digits_to_spoken(m.group(1))}"
    text = re.sub(r'\bMRN\s*(\d+)\b', replace_mrn, text)

    # 5. Fix dosage — 25mg → twenty five milligrams
    def replace_mg(m):
        num  = m.group(1)
        unit = m.group(2).lower()
        unit_map = {
            'mg':'milligrams', 'ml':'millilitres',
            'mcg':'micrograms', 'g':'grams'
        }
        return f"{num} {unit_map.get(unit, unit)}"
    text = re.sub(
        r'\b(\d+)\s*(mg|ml|mcg|g)\b',
        replace_mg, text, flags=re.IGNORECASE
    )

    # 6. Fix currency — $150 → one hundred and fifty dollars
    def replace_currency(m):
        amount = int(m.group(1))
        return f"{amount} dollars"
    text = re.sub(r'\$(\d+)', replace_currency, text)

    # 7. Fix drug names
    for drug, pronunciation in DRUG_NAMES.items():
        text = re.sub(
            rf'\b{drug}\b', pronunciation, text,
            flags=re.IGNORECASE
        )

    # 8. Remove leftover symbols Rime struggles with
    text = text.replace('%', ' percent')
    text = text.replace('&', ' and ')
    text = text.replace('+', ' plus ')
    text = text.replace('=', ' equals ')
    text = text.replace('#', ' number ')

    return text.strip()