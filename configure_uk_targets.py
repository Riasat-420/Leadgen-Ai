from pathlib import Path

path = Path(__file__).parent / 'backend' / 'config.py'
content = path.read_text(encoding='utf-8')
start = content.index('DEFAULT_TARGETS = [')
content = content[:start] + '''DEFAULT_TARGETS = [
    {"platform": "google_maps", "category": "independent dental clinic", "city": "Birmingham", "country": "United Kingdom", "label": "Independent dental clinics — Birmingham"},
    {"platform": "google_maps", "category": "independent physiotherapy clinic", "city": "Birmingham", "country": "United Kingdom", "label": "Independent physiotherapy clinics — Birmingham"},
    {"platform": "google_maps", "category": "independent podiatry clinic", "city": "Birmingham", "country": "United Kingdom", "label": "Independent podiatry clinics — Birmingham"},
    {"platform": "google_maps", "category": "independent optician", "city": "Birmingham", "country": "United Kingdom", "label": "Independent opticians — Birmingham"},
    {"platform": "google_maps", "category": "independent dental clinic", "city": "London", "country": "United Kingdom", "label": "Independent dental clinics — London"},
    {"platform": "google_maps", "category": "independent physiotherapy clinic", "city": "Manchester", "country": "United Kingdom", "label": "Independent physiotherapy clinics — Manchester"},
    {"platform": "google_maps", "category": "independent podiatry clinic", "city": "Glasgow", "country": "United Kingdom", "label": "Independent podiatry clinics — Glasgow"},
    {"platform": "google_maps", "category": "independent optician", "city": "Cardiff", "country": "United Kingdom", "label": "Independent opticians — Cardiff"},
]
'''
path.write_text(content, encoding='utf-8')
print('Configured eight UK small-clinic quick targets.')
