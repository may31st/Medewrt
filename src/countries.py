"""Country attribution for collected records. Rules only; ambiguous text stays unknown."""
import re
from urllib.parse import urlsplit

# code: (Vietnamese label, names matched on word boundaries, names matched as substrings)
COUNTRIES = {
    "VN": ("Việt Nam", ("Vietnam", "Viet Nam", "Việt Nam", "Hà Nội", "Hanoi", "TP.HCM", "TP HCM", "Ho Chi Minh"), ("越南", "베트남", "ベトナム")),
    "CN": ("Trung Quốc", ("China", "People's Republic of China", "Trung Quốc", "Beijing", "Shanghai", "Shenzhen", "Guangzhou"), ("中国", "中國", "중국")),
    "HK": ("Hồng Kông", ("Hong Kong", "Hồng Kông"), ("香港", "홍콩")),
    "TW": ("Đài Loan", ("Taiwan", "Đài Loan", "Taipei"), ("台灣", "台湾", "臺灣", "대만")),
    "KR": ("Hàn Quốc", ("South Korea", "Republic of Korea", "Korea", "Hàn Quốc", "Seoul"), ("한국", "대한민국", "韓国", "韩国", "韓國")),
    "JP": ("Nhật Bản", ("Japan", "Nhật Bản", "Tokyo"), ("日本",)),
    "SG": ("Singapore", ("Singapore",), ("新加坡", "싱가포르", "シンガポール")),
    "MY": ("Malaysia", ("Malaysia", "Kuala Lumpur", "Johor"), ("马来西亚", "馬來西亞")),
    "TH": ("Thái Lan", ("Thailand", "Thái Lan", "Bangkok"), ("泰国", "泰國")),
    "ID": ("Indonesia", ("Indonesia", "Jakarta"), ()),
    "PH": ("Philippines", ("Philippines",), ()),
    "IN": ("Ấn Độ", ("India", "Ấn Độ"), ()),
    "PK": ("Pakistan", ("Pakistan",), ()),
    "BD": ("Bangladesh", ("Bangladesh",), ()),
    "NP": ("Nepal", ("Nepal",), ()),
    "LK": ("Sri Lanka", ("Sri Lanka",), ()),
    "IR": ("Iran", ("Iran",), ()),
    "SA": ("Ả Rập Xê Út", ("Saudi Arabia",), ()),
    "IL": ("Israel", ("Israel",), ()),
    "US": ("Hoa Kỳ", ("United States", "USA", "U.S.", "Hoa Kỳ"), ("美国", "美國", "미국")),
    "CA": ("Canada", ("Canada",), ()),
    "MX": ("Mexico", ("Mexico", "México"), ()),
    "BR": ("Brazil", ("Brazil", "Brasil"), ()),
    "GB": ("Vương quốc Anh", ("United Kingdom", "UK", "U.K.", "England", "Scotland", "Wales", "Britain"), ("英国", "英國", "영국")),
    "IE": ("Ireland", ("Ireland",), ()),
    "DE": ("Đức", ("Germany", "Deutschland"), ()),
    "FR": ("Pháp", ("France",), ()),
    "ES": ("Tây Ban Nha", ("Spain", "España"), ()),
    "IT": ("Ý", ("Italy", "Italia"), ()),
    "NL": ("Hà Lan", ("Netherlands",), ()),
    "SE": ("Thụy Điển", ("Sweden",), ()),
    "NO": ("Na Uy", ("Norway",), ()),
    "DK": ("Đan Mạch", ("Denmark",), ()),
    "FI": ("Phần Lan", ("Finland",), ()),
    "CH": ("Thụy Sĩ", ("Switzerland",), ()),
    "PL": ("Ba Lan", ("Poland",), ()),
    "TR": ("Thổ Nhĩ Kỳ", ("Türkiye", "Turkiye"), ()),
    "AU": ("Úc", ("Australia",), ("澳大利亚", "호주")),
    "NZ": ("New Zealand", ("New Zealand",), ()),
    "ET": ("Ethiopia", ("Ethiopia",), ()),
    "NG": ("Nigeria", ("Nigeria",), ()),
    "KE": ("Kenya", ("Kenya",), ()),
    "GH": ("Ghana", ("Ghana",), ()),
    "UG": ("Uganda", ("Uganda",), ()),
    "TZ": ("Tanzania", ("Tanzania",), ()),
    "ZA": ("Nam Phi", ("South Africa",), ()),
    "EG": ("Ai Cập", ("Egypt",), ()),
    # Added for the Numbeo-60 and priority markets (v2). Local spellings and capitals; ambiguous short words are
    # left out ("Nga" and "Ý" are also Vietnamese words or names, so only "nước Nga", "nước Ý" count).
    "RU": ("Nga", ("Russia", "Russian Federation", "Moscow", "Moskva", "nước Nga", "Rusia", "Russie", "Russland"),
           ("Россия", "России", "Москв", "俄罗斯", "러시아", "ロシア")),
    "CU": ("Cuba", ("Cuba", "Havana", "La Habana"), ()),
    "HR": ("Croatia", ("Croatia", "Hrvatska", "Hrvatskoj", "Zagreb"), ()),
    "KH": ("Campuchia", ("Cambodia", "Campuchia", "Phnom Penh"), ("កម្ពុជា",)),
    "LA": ("Lào", ("Laos", "Lao PDR", "Vientiane", "nước Lào"), ()),
    "MM": ("Myanmar", ("Myanmar", "Burma", "Yangon", "Mianma"), ()),
    "BN": ("Brunei", ("Brunei",), ()),
    "TL": ("Đông Timor", ("Timor-Leste", "East Timor", "Đông Timor"), ()),
    "AT": ("Áo", ("Austria", "Österreich", "Vienna", "Wien"), ()),
    "BE": ("Bỉ", ("Belgium", "Belgique", "België", "Brussels", "Bruxelles"), ()),
    "PT": ("Bồ Đào Nha", ("Portugal", "Bồ Đào Nha", "Lisbon", "Lisboa"), ()),
    "GR": ("Hy Lạp", ("Greece", "Hy Lạp", "Athens"), ("Ελλάδα",)),
    "CZ": ("Séc", ("Czech Republic", "Czechia", "Česko", "Česká republika", "Prague", "Praha"), ()),
    "SI": ("Slovenia", ("Slovenia", "Slovenija", "Ljubljana"), ()),
    "EE": ("Estonia", ("Estonia", "Eesti", "Tallinn"), ()),
    "LT": ("Litva", ("Lithuania", "Lietuva", "Vilnius"), ()),
    "LV": ("Latvia", ("Latvia", "Latvija", "Riga"), ()),
    "IS": ("Iceland", ("Iceland", "Ísland", "Reykjavík", "Reykjavik"), ()),
    "AR": ("Argentina", ("Argentina", "Buenos Aires"), ()),
    "CL": ("Chile", ("Chile", "Santiago de Chile"), ()),
    "CO": ("Colombia", ("Colombia", "Bogotá", "Bogota"), ()),
    "AE": ("UAE", ("United Arab Emirates", "UAE", "Dubai", "Abu Dhabi"), ()),
    "QA": ("Qatar", ("Qatar", "Doha"), ()),
}
# Local and Vietnamese names of countries already listed above (v2).
_MORE = {"FR": ("nước Pháp", "Paris"), "DE": ("nước Đức", "Berlin"), "GB": ("nước Anh", "London", "Luân Đôn"),
         "IT": ("nước Ý", "Rome", "Roma", "Milano"), "ES": ("Tây Ban Nha", "Madrid"), "NL": ("Hà Lan", "Nederland", "Amsterdam"),
         "SE": ("Thụy Điển", "Sverige", "Stockholm"), "NO": ("Norge", "Oslo"), "DK": ("Danmark", "Copenhagen", "København"),
         "FI": ("Suomi", "Helsinki"), "PL": ("Polska", "Warsaw", "Warszawa"),
         "CH": ("Thụy Sĩ", "Schweiz", "Suisse", "Svizzera", "Zürich", "Zurich", "Genève", "Geneva", "Bern"),
         "AU": ("Úc", "Sydney", "Melbourne"), "NZ": ("Auckland", "Wellington"), "IN": ("New Delhi", "Mumbai"),
         "PH": ("Pilipinas", "Manila"), "SG": ("Singapura",), "IL": ("Tel Aviv", "Jerusalem"), "TH": ("Thai Lan",),
         # v3 (19/11/2026, việc 55): Brazilian posts were labelled Portugal; US-only programmes named without the country.
         "US": ("Medicaid", "Black Maternal Health Week"),
         "ID": ("Jawa", "Bali"), "BR": ("São Paulo", "Rio de Janeiro", "Brasília", "Belo Horizonte", "Lula", "R$"), "MX": ("Ciudad de México",), "TR": ("Istanbul", "İstanbul", "Ankara")}
_SUBSTR = {"IL": ("ישראל",), "IN": ("भारत", "印度"), "TH": ("ประเทศไทย",), "FR": ("法国", "프랑스", "フランス"),
           "DE": ("德国", "독일", "ドイツ"), "IT": ("意大利", "이탈리아"), "NL": ("荷兰", "네덜란드"), "SE": ("瑞典", "스웨덴"),
           "CH": ("瑞士", "스위스"), "IE": ("爱尔兰",), "NZ": ("新西兰", "뉴질랜드")}
# Gazetteer (01/12/2026, docs/Phan bien toi uu khau 1-7 2026-12-01.md 3.5): cities and provinces that name the country
# when the country itself is not named. Latin names match as words; CJK and Cyrillic names match as substrings.
# Left out on purpose: Korean city names that are common words (대구 = cod), "蒙古" (contains 内蒙古, Inner Mongolia),
# US states that are also names or countries (Georgia, Washington, Virginia).
COUNTRIES.setdefault("KZ", ("Kazakhstan", ("Kazakhstan", "Qazaqstan"), ("Казахстан", "Қазақстан", "哈萨克斯坦", "카자흐스탄")))
COUNTRIES.setdefault("MN", ("Mông Cổ", ("Mongolia", "Mông Cổ"), ("Монгол Улс", "蒙古国", "몽골")))
_PLACES = {
    "KZ": (("Astana", "Almaty", "Atyrau", "Shymkent", "Karaganda", "Aktobe"), ("Астана", "Алматы", "Атырау", "Шымкент")),
    "MN": (("Ulaanbaatar", "Ulan Bator"), ("Улаанбаатар", "울란바토르")),
    "CN": (("Hangzhou", "Chengdu", "Wuhan", "Nanjing", "Shenyang", "Tianjin", "Chongqing", "Xi'an", "Suzhou", "Qingdao"),
           ("北京", "上海", "广州", "廣州", "深圳", "杭州", "南京", "成都", "重庆", "重慶", "武汉", "武漢", "西安", "沈阳", "瀋陽",
            "天津", "苏州", "蘇州", "长沙", "長沙", "郑州", "鄭州", "青岛", "青島", "大连", "大連", "厦门", "廈門", "福州", "济南",
            "合肥", "昆明", "哈尔滨", "长春", "兰州", "宁波", "无锡", "东莞", "佛山", "石家庄", "太原", "南昌", "贵阳", "南宁")),
    "TW": (("Kaohsiung", "Taichung", "Tainan", "Hsinchu", "Taoyuan"),
           ("台北", "臺北", "新北", "台中", "臺中", "台南", "臺南", "高雄", "新竹", "桃園", "타이베이")),
    "JP": (("Osaka", "Kyoto", "Yokohama", "Nagoya", "Sapporo", "Fukuoka", "Kobe", "Sendai", "Hiroshima"),
           ("東京", "东京", "大阪", "京都", "横浜", "名古屋", "札幌", "福岡", "神戸", "仙台", "広島", "도쿄", "오사카")),
    "KR": (("Busan", "Incheon", "Daegu", "Daejeon", "Gwangju", "Jeju", "Gyeonggi", "Suwon", "Seongnam", "Goyang", "Yongin",
            "Changwon", "Cheongju", "Jeonju", "Pohang", "Gangneung", "Uijeongbu", "Gimhae", "Suncheon", "Namwon",
            "Pyeongtaek", "Nonsan", "Yeonggwang", "Yeongju", "Gimcheon", "Taebaek", "Andong", "Haenam", "Gangjin",
            "Siheung", "Hongseong", "Wonju", "Chungcheong", "Jeolla", "Gyeongsang", "Gangwon"),
           ("서울시", "부산시", "인천시", "순천시", "남원시", "평택시", "논산시", "영광군", "영주시", "김천시", "태백시", "안동시",
            "首尔", "首爾", "釜山")),
    "DE": (("Berlin",), ()),
    "US": (("New York", "Los Angeles", "Chicago", "Houston", "St. Louis", "Boston", "Seattle", "San Francisco",
            "California", "Texas", "Florida", "Ohio", "Michigan", "Pennsylvania", "Illinois", "Massachusetts"), ()),
    "VN": (("Hà Nội", "Hanoi", "TP.HCM", "TP HCM", "Hồ Chí Minh", "Đà Nẵng", "Hải Phòng", "Cần Thơ"), ()),
}
for _code, (_words_more, _parts_more) in _PLACES.items():
    _label, _words, _parts = COUNTRIES[_code]
    COUNTRIES[_code] = (_label, tuple(dict.fromkeys(_words + _words_more)), tuple(dict.fromkeys(_parts + _parts_more)))
# Korean "인도" (India) is left out: it is part of "인도네시아" (Indonesia).
for _code, _names in _MORE.items():
    _label, _words, _parts = COUNTRIES[_code]
    COUNTRIES[_code] = (_label, _words + _names, _parts)
for _code, _names in _SUBSTR.items():
    _label, _words, _parts = COUNTRIES[_code]
    COUNTRIES[_code] = (_label, _words, _parts + _names)
# Names left out on purpose because they are also common words or names: Georgia, Jordan, Chad, Turkey, Guinea.
# Demonyms ("Chinese", "Korean") are left out: in this domain they often describe ethnicity, not location.
TLD = {"vn": "VN", "cn": "CN", "hk": "HK", "tw": "TW", "kr": "KR", "jp": "JP", "sg": "SG", "my": "MY",
       "th": "TH", "id": "ID", "ph": "PH", "in": "IN", "uk": "GB", "ie": "IE", "de": "DE", "fr": "FR",
       "es": "ES", "it": "IT", "nl": "NL", "au": "AU", "nz": "NZ", "ca": "CA",
       # v2 (".co", ".me", ".io", ".tv" stay out: used by sites from anywhere)
       "ru": "RU", "cu": "CU", "hr": "HR", "kh": "KH", "la": "LA", "mm": "MM", "bn": "BN", "tl": "TL", "at": "AT",
       "be": "BE", "pt": "PT", "gr": "GR", "cz": "CZ", "si": "SI", "ee": "EE", "lt": "LT", "lv": "LV", "is": "IS",
       "se": "SE", "no": "NO", "dk": "DK", "fi": "FI", "pl": "PL", "ch": "CH", "il": "IL", "tr": "TR", "br": "BR",
       "mx": "MX", "za": "ZA", "ar": "AR", "cl": "CL", "ae": "AE", "qa": "QA"}

COUNTRIES.setdefault("MC", ("Monaco", ("Monaco",), ()))
_WORDS = [(code, re.compile(r"(?<![\w.])(?:" + "|".join(re.escape(n) for n in sorted(words, key=len, reverse=True))
                            + r")(?!\w)", re.IGNORECASE))
          for code, (_, words, _) in COUNTRIES.items()]
_CASED = re.compile(r"(?<![\w.])(?:UK|USA|US|UAE|U\.S\.|U\.K\.)(?!\w)")  # upper case only: "us" is a pronoun
_ABBREVIATIONS = {"UK", "USA", "US", "UAE"}


# Vietnamese names for ISO codes that can come from OpenAlex affiliations but have no matching rules above.
ISO_NAMES_VI = {"JO": "Jordan", "MA": "Maroc", "LB": "Liban", "IQ": "Iraq", "TN": "Tunisia", "DZ": "Algérie",
                "PE": "Peru", "EC": "Ecuador", "UY": "Uruguay", "PY": "Paraguay", "BO": "Bolivia", "VE": "Venezuela",
                "RW": "Rwanda", "ZM": "Zambia", "MW": "Malawi", "ZW": "Zimbabwe", "CM": "Cameroon", "SN": "Sénégal",
                "HU": "Hungary", "RO": "Romania", "BG": "Bulgaria", "RS": "Serbia", "SK": "Slovakia", "UA": "Ukraina",
                "KZ": "Kazakhstan", "MN": "Mông Cổ", "JM": "Jamaica", "CY": "Síp", "LU": "Luxembourg", "OM": "Oman",
                "KW": "Kuwait", "BH": "Bahrain", "SD": "Sudan", "SO": "Somalia", "MZ": "Mozambique", "AO": "Angola",
                "MC": "Monaco"}
# ISO 3166-1 alpha-2 from Debian iso-codes. Display names are separate from text recognition.
ISO_DISPLAY_NAMES = dict(line.split("|", 1) for line in """AD|Andorra
AE|Các Tiểu Vương quốc Ả Rập Thống nhất
AF|Afghanistan
AG|Antigua và Barbuda
AI|Anguilla
AL|Albania
AM|Armenia
AO|Angola
AQ|Nam Cực
AR|Argentina
AS|Samoa thuộc Mỹ
AT|Áo
AU|Úc
AW|Aruba
AX|Quần đảo Åland
AZ|Azerbaijan
BA|Bosnia và Herzegovina
BB|Barbados
BD|Bangladesh
BE|Bỉ
BF|Burkina Faso
BG|Bulgaria
BH|Bahrain
BI|Burundi
BJ|Benin
BL|St. Barthélemy
BM|Bermuda
BN|Brunei
BO|Bolivia
BQ|Ca-ri-bê Hà Lan
BR|Brazil
BS|Bahamas
BT|Bhutan
BV|Đảo Bouvet
BW|Botswana
BY|Belarus
BZ|Belize
CA|Canada
CC|Quần đảo Cocos (Keeling)
CD|Congo - Kinshasa
CF|Cộng hòa Trung Phi
CG|Congo - Brazzaville
CH|Thụy Sĩ
CI|Côte d’Ivoire
CK|Quần đảo Cook
CL|Chile
CM|Cameroon
CN|Trung Quốc
CO|Colombia
CR|Costa Rica
CU|Cuba
CV|Cape Verde
CW|Curaçao
CX|Đảo Giáng Sinh
CY|Síp
CZ|Séc
DE|Đức
DJ|Djibouti
DK|Đan Mạch
DM|Dominica
DO|Cộng hòa Dominica
DZ|Algeria
EC|Ecuador
EE|Estonia
EG|Ai Cập
EH|Tây Sahara
ER|Eritrea
ES|Tây Ban Nha
ET|Ethiopia
FI|Phần Lan
FJ|Fiji
FK|Quần đảo Falkland (Islas Malvinas)
FM|Micronesia
FO|Quần đảo Faroe
FR|Pháp
GA|Gabon
GB|Vương quốc Anh
GD|Grenada
GE|Georgia
GF|Guiana thuộc Pháp
GG|Guernsey
GH|Ghana
GI|Gibraltar
GL|Greenland
GM|Gambia
GN|Guinea
GP|Guadeloupe
GQ|Guinea Xích Đạo
GR|Hy Lạp
GS|Nam Georgia & Quần đảo Nam Sandwich
GT|Guatemala
GU|Guam
GW|Guinea-Bissau
GY|Guyana
HK|Hồng Kông
HM|Quần đảo Heard và McDonald
HN|Honduras
HR|Croatia
HT|Haiti
HU|Hungary
ID|Indonesia
IE|Ireland
IL|Israel
IM|Đảo Man
IN|Ấn Độ
IO|Lãnh thổ Ấn Độ Dương thuộc Anh
IQ|Iraq
IR|Iran
IS|Iceland
IT|Italy
JE|Jersey
JM|Jamaica
JO|Jordan
JP|Nhật Bản
KE|Kenya
KG|Kyrgyzstan
KH|Campuchia
KI|Kiribati
KM|Comoros
KN|St. Kitts và Nevis
KP|Triều Tiên
KR|Hàn Quốc
KW|Kuwait
KY|Quần đảo Cayman
KZ|Kazakhstan
LA|Lào
LB|Li-băng
LC|St. Lucia
LI|Liechtenstein
LK|Sri Lanka
LR|Liberia
LS|Lesotho
LT|Litva
LU|Luxembourg
LV|Latvia
LY|Libya
MA|Ma-rốc
MC|Monaco
MD|Moldova
ME|Montenegro
MF|St. Martin
MG|Madagascar
MH|Quần đảo Marshall
MK|Bắc Macedonia
ML|Mali
MM|Myanmar (Miến Điện)
MN|Mông Cổ
MO|Macao
MP|Quần đảo Bắc Mariana
MQ|Martinique
MR|Mauritania
MS|Montserrat
MT|Malta
MU|Mauritius
MV|Maldives
MW|Malawi
MX|Mexico
MY|Malaysia
MZ|Mozambique
NA|Namibia
NC|New Caledonia
NE|Niger
NF|Đảo Norfolk
NG|Nigeria
NI|Nicaragua
NL|Hà Lan
NO|Na Uy
NP|Nepal
NR|Nauru
NU|Niue
NZ|New Zealand
OM|Oman
PA|Panama
PE|Peru
PF|Polynesia thuộc Pháp
PG|Papua New Guinea
PH|Philippines
PK|Pakistan
PL|Ba Lan
PM|Saint Pierre và Miquelon
PN|Quần đảo Pitcairn
PR|Puerto Rico
PS|Palestine
PT|Bồ Đào Nha
PW|Palau
PY|Paraguay
QA|Qatar
RE|Réunion
RO|Romania
RS|Serbia
RU|Nga
RW|Rwanda
SA|Ả Rập Xê-út
SB|Quần đảo Solomon
SC|Seychelles
SD|Sudan
SE|Thụy Điển
SG|Singapore
SH|St. Helena
SI|Slovenia
SJ|Svalbard và Jan Mayen
SK|Slovakia
SL|Sierra Leone
SM|San Marino
SN|Senegal
SO|Somalia
SR|Suriname
SS|Nam Sudan
ST|São Tomé và Príncipe
SV|El Salvador
SX|Sint Maarten
SY|Syria
SZ|Eswatini
TC|Quần đảo Turks và Caicos
TD|Chad
TF|Lãnh thổ phía Nam Thuộc Pháp
TG|Togo
TH|Thái Lan
TJ|Tajikistan
TK|Tokelau
TL|Timor-Leste
TM|Turkmenistan
TN|Tunisia
TO|Tonga
TR|Thổ Nhĩ Kỳ
TT|Trinidad và Tobago
TV|Tuvalu
TW|Đài Loan
TZ|Tanzania
UA|Ukraina
UG|Uganda
UM|Các tiểu đảo xa của Hoa Kỳ
US|Hoa Kỳ
UY|Uruguay
UZ|Uzbekistan
VA|Thành Vatican
VC|St. Vincent và Grenadines
VE|Venezuela
VG|Quần đảo Virgin thuộc Anh
VI|Quần đảo Virgin thuộc Hoa Kỳ
VN|Việt Nam
VU|Vanuatu
WF|Wallis và Futuna
WS|Samoa
YE|Yemen
YT|Mayotte
ZA|Nam Phi
ZM|Zambia
ZW|Zimbabwe""".splitlines())
COUNTRY_CODES = ISO_DISPLAY_NAMES.keys()
COUNTRY_QUOTE_ALIASES = {
    "ML": ("Mali",),
    "KG": ("Kyrgyzstan", "Кыргызстан", "Кыргызстана", "Бишкек", "Bishkek"),
    # Appointment and study-site location verified by Riley Children's Health.
    "US": ("Riley Maternity Tower",),
}


def label(code):
    if not code:
        return code
    return COUNTRIES[code][0] if code in COUNTRIES else ISO_NAMES_VI.get(code, ISO_DISPLAY_NAMES.get(code, code))


# Outlet names that contain a place but say nothing about where the story happens (01/12/2026, gazetteer).
_OUTLETS = re.compile(r"(?:The )?(?:New York (?:Times|Post|Magazine)|Los Angeles Times|Chicago Tribune|Boston Globe|"
                      r"Houston Chronicle|San Francisco Chronicle|Seattle Times|Texas Tribune|South China Morning Post)", re.IGNORECASE)


def mentions(text):
    """Country codes named in text, ordered by first mention."""
    if not text:
        return []
    text = _OUTLETS.sub(lambda m: " " * len(m.group()), text)  # same length: positions stay comparable
    found = {}
    for code, pattern in _WORDS:
        for match in pattern.finditer(text):
            # Short abbreviations only count in their upper-case form ("us" and "uk" are not countries).
            if match.group().replace(".", "").upper() in _ABBREVIATIONS and not _CASED.fullmatch(match.group()):
                continue
            found[code] = min(found.get(code, match.start()), match.start())
            break
    for code, (_, _, parts) in COUNTRIES.items():
        positions = [text.find(part) for part in parts if part in text]
        if positions:
            found[code] = min(found.get(code, min(positions)), min(positions))
    # "Korea" inside "North Korea" and a Hong Kong address ending in "China" are the usual false hits.
    if "KR" in found and re.search(r"North Korea", text, re.IGNORECASE) and not re.search(
            r"South Korea|Republic of Korea|Seoul|한국", text, re.IGNORECASE):
        del found["KR"]
    return sorted(found, key=found.get)


def affiliation_country(affiliation):
    """Country at the end of an author affiliation, e.g. '..., Harbin, People's Republic of China.'"""
    if not affiliation:
        return None
    tail = re.split(r"[;]", affiliation.strip().rstrip("."))[-1]
    in_tail = mentions(tail)
    if "HK" in in_tail:  # "Hong Kong, China" is a Hong Kong address
        return "HK"
    found = mentions(tail.rsplit(",", 1)[-1]) or in_tail
    return found[-1] if found else None


def domain_country(url):
    host = urlsplit(url or "").hostname or ""
    return TLD.get(host.rsplit(".", 1)[-1])


def source_regions(source_id, source):
    """Geographic coverage of a route, separate from the country an item is about."""
    # Searches run in another market for a country Bing does not serve (Cuba via ES, Cambodia via US).
    market = source.get("target_country") or source.get("market")
    if market:
        return ["GB" if code == "UK" else code for code in market.split("/")]
    if source_id in {"F14", "F01-gmail"}:
        return ["HK" if source_id == "F14" else "VN"]
    mode = source.get("mode")
    if mode in {"europe_pmc", "crossref", "pubmed"} or source.get("publisher") == "PLOS ONE":
        return ["global"]
    if mode in {"ndl_search", "govuk_search", "naver_news", "naver_cafe"}:
        return [{"ndl_search": "JP", "govuk_search": "GB"}.get(mode, "KR")]
    if mode == "dtk_bilibili":
        return ["CN"]
    host = urlsplit(source.get("url") or source.get("publisher_url") or "").hostname or ""
    for domain, region in (("fda.gov", "US"), ("gov.uk", "GB"), ("canada.ca", "CA"), ("hkexnews.hk", "HK")):
        if host == domain or host.endswith("." + domain):
            return [region]
    suffix = host.rsplit(".", 1)[-1]
    return [suffix.upper()] if suffix in {"vn", "jp", "kr", "tw", "sg", "au", "my", "de", "fr"} else []


# Routes that run a query in a market (search engines, social search): their market says where the search ran,
# not where the item comes from. Fixed outlets (RSS, web pages, newsletters) say where the publisher is.
QUERY_MODES = {"bing_news", "gdelt_doc", "brave_web", "naver_news", "naver_cafe", "bluesky_search", "mastodon_tag",
               "youtube_search", "youtube_ytdlp", "youtube_feed", "apify_tiktok", "apify_facebook", "apify_xhs", "apify_instagram", "apify_threads", "apify_x", "apify_naver", "apify_naver_place", "omkar_tiktok_comments",
               "bilibili_search", "dtk_bilibili", "reddit_arctic", "x_recent", "threads_search", "openalex"}
BODY_WINDOW = 1500
# 01/12/2026: on a global platform the route's market is only where the search ran. On weeks 16-29/11, 343 kept
# YouTube videos took it as their country (English videos as Saudi Arabia, France, Brazil, Germany); golden country:
# search_market 2/6 right. Their country now comes from the text, the draft (Luna) or a single-country language.
GLOBAL_PLATFORM_MODES = {"youtube_search", "youtube_ytdlp", "youtube_feed", "apify_tiktok",
                         "omkar_tiktok_comments", "apify_instagram", "apify_facebook", "apify_threads", "apify_x", "threads_search",
                         "x_recent", "bluesky_search", "mastodon_tag", "reddit_arctic"}
# Chinese domestic platforms on .com hosts (.cn is already the domain rule): simplified-Chinese posts there are about
# China (golden country: 4 Weibo misses; week 23/11: 106 kept Weibo records without a country).
CN_PLATFORMS = ("weibo.com", "weibo.cn", "sohu.com", "zhihu.com", "xiaohongshu.com", "douyin.com", "toutiao.com",
                "163.com", "qq.com", "baidu.com", "bilibili.com", "kuaishou.com", "sina.com", "ifeng.com", "thepaper.cn")


# 08/12/2026: a country subreddit says where the poster lives (r/singapore, r/askSingapore, r/malaysia are the live
# routes in sources.json; the others are the disabled "restricted" Reddit routes). Global ones (beyondthebump,
# NewParents, BabyBumps) say nothing. The record keeps `subreddit` from Arctic Shift; the URL /comments/<id> does not.
SUBREDDIT_COUNTRY = {"singapore": "SG", "asksingapore": "SG", "malaysia": "MY", "hongkong": "HK", "taiwan": "TW",
                     "indonesia": "ID", "philippines": "PH", "vietnam": "VN", "australia": "AU", "newzealand": "NZ",
                     "unitedkingdom": "GB", "canada": "CA", "india": "IN", "brasil": "BR", "de": "DE", "france": "FR",
                     "italy": "IT", "mexico": "MX", "korea": "KR", "japanlife": "JP"}


def subreddit_country(record):
    code = SUBREDDIT_COUNTRY.get((record.get("subreddit") or "").lower())
    return code if code in COUNTRIES else None


def platform_home(record):
    host = (urlsplit(record.get("url") or "").hostname or "").lower()
    if (record.get("language") or "").lower() in {"zh", "zh-hans", "zh-cn"} and any(
            host == d or host.endswith("." + d) for d in CN_PLATFORMS):
        return "CN"
    return None


def _single(codes):
    codes = set(codes) - {"global"}
    return next(iter(codes)) if len(codes) == 1 else None


BODY_SINGLE = True  # 09/12/2026: text_body only when the body names one country (bench switch)


def attribute(record, sources):
    """Country fields for an exported record. `sources` maps source_id to its registry entry.

    Order of evidence, strongest first (v2):
      text_title   country named in the title                       high (medium if several are named)
      platform     region of the poster (TikTok) or outlet (GDELT)  medium
      community    country subreddit the post was made in            medium
      affiliation  first author's institution (research)            medium
      text_body    country named in the first 1500 characters       medium
      publisher    country of a fixed outlet (RSS, page, newsletter) medium
      domain       country-code top-level domain of the URL         low
      search_market market a search ran in                          low
    """
    fixed, market, platform_market = set(), set(), set()
    for key, entry in sources.items():
        mode = entry.get("mode")
        bucket = fixed if mode not in QUERY_MODES else platform_market if mode in GLOBAL_PLATFORM_MODES else market
        bucket.update(source_regions(key, entry))
    source_country, market_country = _single(fixed), _single(market)
    # The stored search_market is only the market of the last search that saw the item: use it only when the
    # registry knows no market at all, never to break a tie between several (25/11: a Japanese note.com post
    # found by Bing in 8 markets was labelled Kenya).
    if (not market_country and not (market - {"global"}) and not (platform_market - {"global"})
            and record.get("search_market") in COUNTRIES):
        market_country = record["search_market"]
    in_title = mentions(record.get("title") or "")
    in_body = mentions((record.get("evidence_excerpt") or "")[:BODY_WINDOW])
    subject = list(dict.fromkeys(in_title + in_body))
    platform = record.get("video_region") or record.get("publisher_country")
    for basis, value, confidence in (
            ("text_title", in_title[0] if in_title else None, "high" if len(in_title) == 1 else "medium"),
            ("platform", platform if platform in COUNTRIES else None, "medium"),
            ("community", subreddit_country(record), "medium"),
            ("affiliation", record.get("affiliation_country"), "medium"),
            # 09/12/2026: only when the body names one country. The first of several was often an organisation or
            # an outlet ("미국피부과학회", "BBC studios in Manchester"); golden dev 89 -> 90/104, test unchanged.
            ("text_body", in_body[0] if in_body and (len(set(in_body)) == 1 or not BODY_SINGLE) else None, "medium"),
            ("publisher", source_country, "medium"),
            ("platform_home", platform_home(record), "medium"),
            ("domain", domain_country(record.get("url")), "low"),
            ("search_market", market_country, "low")):
        if value:
            return dict(country=value, country_basis=basis, country_confidence=confidence, subject_countries=subject,
                        source_country=source_country, market_country=market_country)
    return dict(country=None, country_basis="unknown", country_confidence=None, subject_countries=subject,
                source_country=source_country, market_country=market_country or _single(platform_market))


# ---------- report-time fallbacks (18/11/2026), used only when the rules above found nothing ----------
# Measured on the store (18/11): records whose country is known from their text or outlet, share where the language
# alone gives the same country: id 94%, vi 88%, ja 86%, ko 73%, it 100% (10/10); en 17%, es 0%, pt 0%, nl 67%, de 50%.
# Only languages spoken mainly in one country are listed; en, es, pt, zh, ar, fr, de, nl, ru, ms are left out.
SINGLE_COUNTRY_LANGUAGES = {"ja": "JP", "ko": "KR", "vi": "VN", "th": "TH", "id": "ID", "it": "IT", "pl": "PL",
                            "sv": "SE", "no": "NO", "nb": "NO", "da": "DK", "fi": "FI", "he": "IL", "tr": "TR",
                            "el": "GR", "hr": "HR", "cs": "CZ", "hu": "HU",
                            # 01/12/2026: kept stories of 16-29/11 whose country came from their text: nl 15/16 NL.
                            # de 78%, ru 80% (n=10), fr 72% stay out.
                            "nl": "NL",
                            # national languages spoken almost only in one country (golden 23/11: two Latvian posts
                            # had no country)
                            "lv": "LV", "lt": "LT", "et": "EE", "sk": "SK", "sl": "SI", "bg": "BG", "is": "IS"}
BASIS_NOTE = {"author": "theo tác giả", "language": "suy theo ngôn ngữ", "channel": "theo kênh",
              "domain": "ước tính theo tên miền", "search_market": "ước tính theo thị trường tìm kiếm",
              "text_hint": "địa danh chưa được đối chiếu", "title_hint": "tiêu đề nhắc nhiều nước",
              "review_model": "đối chiếu nguồn", "admin_review": "admin xác nhận",
              "community": "theo cộng đồng đăng bài (subreddit)"}
HINT_NOTE = {"domain": "theo tên miền", "search_market": "theo thị trường tìm kiếm",
             "language": BASIS_NOTE["language"], "channel": BASIS_NOTE["channel"]}
DOI = re.compile(r"10\.\d{4,9}/[^\s?#]+")


def language_country(language):
    return SINGLE_COUNTRY_LANGUAGES.get((language or "").lower())


def doi_of(record):
    for value in (record.get("doi"), record.get("url")):
        match = DOI.search(value or "")
        if match:
            return match.group().rstrip(".,;)").lower()
    return None


def openalex_authors(doi, fetch):
    """Country of the first author's institution in OpenAlex, else the one country most authors share."""
    work = fetch("https://api.openalex.org/works/doi:" + doi)
    authors = (work or {}).get("authorships") or []
    if authors and authors[0].get("countries"):
        return authors[0]["countries"][0]
    counts = {}
    for author in authors:
        for code in author.get("countries") or []:
            counts[code] = counts.get(code, 0) + 1
    top = sorted(counts.items(), key=lambda kv: -kv[1])
    return top[0][0] if top and (len(top) == 1 or top[0][1] > top[1][1]) else None
