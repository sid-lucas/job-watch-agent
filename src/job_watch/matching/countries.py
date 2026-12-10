"""Countries for the nationality conditions of an ad, compared in code with the facts of the profile (never
sent to a model): the member states of the United Nations, with their names and nationality adjectives in
English and French, and fixed lists of the members of a few groups (EU, EFTA, EEA, CERN).

A name that is not in the table is not recognised: the condition stays to check (the careful choice).
"""
import re

from job_watch.text import fold

# The 193 member states of the United Nations: ISO code | English names | English adjectives | French names |
# French adjectives (masculine; the feminine forms are derived). Alternatives separated by "/".
_TABLE = """
AF|Afghanistan|Afghan|Afghanistan|afghan
AL|Albania|Albanian|Albanie|albanais
DZ|Algeria|Algerian|Algérie|algérien
AD|Andorra|Andorran|Andorre|andorran
AO|Angola|Angolan|Angola|angolais
AG|Antigua and Barbuda|Antiguan|Antigua-et-Barbuda|antiguais
AR|Argentina|Argentine/Argentinian|Argentine|argentin
AM|Armenia|Armenian|Arménie|arménien
AU|Australia|Australian|Australie|australien
AT|Austria|Austrian|Autriche|autrichien
AZ|Azerbaijan|Azerbaijani|Azerbaïdjan|azerbaïdjanais
BS|Bahamas|Bahamian|Bahamas|bahaméen
BH|Bahrain|Bahraini|Bahreïn|bahreïnien
BD|Bangladesh|Bangladeshi|Bangladesh|bangladais
BB|Barbados|Barbadian|Barbade|barbadien
BY|Belarus|Belarusian|Biélorussie/Bélarus|biélorusse
BE|Belgium|Belgian|Belgique|belge
BZ|Belize|Belizean|Belize|bélizien
BJ|Benin|Beninese|Bénin|béninois
BT|Bhutan|Bhutanese|Bhoutan|bhoutanais
BO|Bolivia|Bolivian|Bolivie|bolivien
BA|Bosnia and Herzegovina|Bosnian|Bosnie-Herzégovine|bosnien/bosniaque
BW|Botswana|Botswanan|Botswana|botswanais
BR|Brazil|Brazilian|Brésil|brésilien
BN|Brunei|Bruneian|Brunei|brunéien
BG|Bulgaria|Bulgarian|Bulgarie|bulgare
BF|Burkina Faso|Burkinabe|Burkina Faso|burkinabé
BI|Burundi|Burundian|Burundi|burundais
CV|Cabo Verde/Cape Verde|Cape Verdean|Cap-Vert|cap-verdien
KH|Cambodia|Cambodian|Cambodge|cambodgien
CM|Cameroon|Cameroonian|Cameroun|camerounais
CA|Canada|Canadian|Canada|canadien
CF|Central African Republic|Central African|République centrafricaine|centrafricain
TD|Chad|Chadian|Tchad|tchadien
CL|Chile|Chilean|Chili|chilien
CN|China|Chinese|Chine|chinois
CO|Colombia|Colombian|Colombie|colombien
KM|Comoros|Comorian|Comores|comorien
CG|Republic of the Congo|Congolese|République du Congo|congolais
CD|Democratic Republic of the Congo|Congolese|République démocratique du Congo|congolais
CR|Costa Rica|Costa Rican|Costa Rica|costaricien/costaricain
CI|Côte d'Ivoire/Ivory Coast|Ivorian|Côte d'Ivoire|ivoirien
HR|Croatia|Croatian/Croat|Croatie|croate
CU|Cuba|Cuban|Cuba|cubain
CY|Cyprus|Cypriot|Chypre|chypriote
CZ|Czechia/Czech Republic|Czech|Tchéquie/République tchèque|tchèque
DK|Denmark|Danish|Danemark|danois
DJ|Djibouti|Djiboutian|Djibouti|djiboutien
DM|Dominica|Dominican|Dominique|dominiquais
DO|Dominican Republic|Dominican|République dominicaine|dominicain
EC|Ecuador|Ecuadorian|Équateur|équatorien
EG|Egypt|Egyptian|Égypte|égyptien
SV|El Salvador|Salvadoran|Salvador|salvadorien
GQ|Equatorial Guinea|Equatorial Guinean|Guinée équatoriale|équato-guinéen
ER|Eritrea|Eritrean|Érythrée|érythréen
EE|Estonia|Estonian|Estonie|estonien
SZ|Eswatini/Swaziland|Swazi|Eswatini|swazi
ET|Ethiopia|Ethiopian|Éthiopie|éthiopien
FJ|Fiji|Fijian|Fidji|fidjien
FI|Finland|Finnish|Finlande|finlandais
FR|France|French|France|français
GA|Gabon|Gabonese|Gabon|gabonais
GM|Gambia|Gambian|Gambie|gambien
GE|Georgia|Georgian|Géorgie|géorgien
DE|Germany|German|Allemagne|allemand
GH|Ghana|Ghanaian|Ghana|ghanéen
GR|Greece|Greek|Grèce|grec
GD|Grenada|Grenadian|Grenade|grenadien
GT|Guatemala|Guatemalan|Guatemala|guatémaltèque
GN|Guinea|Guinean|Guinée|guinéen
GW|Guinea-Bissau|Bissau-Guinean|Guinée-Bissau|bissau-guinéen
GY|Guyana|Guyanese|Guyana|guyanien
HT|Haiti|Haitian|Haïti|haïtien
HN|Honduras|Honduran|Honduras|hondurien
HU|Hungary|Hungarian|Hongrie|hongrois
IS|Iceland|Icelandic|Islande|islandais
IN|India|Indian|Inde|indien
ID|Indonesia|Indonesian|Indonésie|indonésien
IR|Iran|Iranian|Iran|iranien
IQ|Iraq|Iraqi|Irak|irakien
IE|Ireland|Irish|Irlande|irlandais
IL|Israel|Israeli|Israël|israélien
IT|Italy|Italian|Italie|italien
JM|Jamaica|Jamaican|Jamaïque|jamaïcain
JP|Japan|Japanese|Japon|japonais
JO|Jordan|Jordanian|Jordanie|jordanien
KZ|Kazakhstan|Kazakh/Kazakhstani|Kazakhstan|kazakh/kazakhstanais
KE|Kenya|Kenyan|Kenya|kényan
KI|Kiribati|I-Kiribati|Kiribati|kiribatien
KW|Kuwait|Kuwaiti|Koweït|koweïtien
KG|Kyrgyzstan|Kyrgyz|Kirghizistan|kirghize
LA|Laos|Lao/Laotian|Laos|laotien
LV|Latvia|Latvian|Lettonie|letton
LB|Lebanon|Lebanese|Liban|libanais
LS|Lesotho|Basotho|Lesotho|lesothan
LR|Liberia|Liberian|Libéria|libérien
LY|Libya|Libyan|Libye|libyen
LI|Liechtenstein|Liechtensteiner|Liechtenstein|liechtensteinois
LT|Lithuania|Lithuanian|Lituanie|lituanien
LU|Luxembourg|Luxembourgish/Luxembourger|Luxembourg|luxembourgeois
MG|Madagascar|Malagasy|Madagascar|malgache
MW|Malawi|Malawian|Malawi|malawien
MY|Malaysia|Malaysian|Malaisie|malaisien/malaysien
MV|Maldives|Maldivian|Maldives|maldivien
ML|Mali|Malian|Mali|malien
MT|Malta|Maltese|Malte|maltais
MH|Marshall Islands|Marshallese|Îles Marshall|marshallais
MR|Mauritania|Mauritanian|Mauritanie|mauritanien
MU|Mauritius|Mauritian|Maurice|mauricien
MX|Mexico|Mexican|Mexique|mexicain
FM|Micronesia|Micronesian|Micronésie|micronésien
MD|Moldova|Moldovan|Moldavie|moldave
MC|Monaco|Monegasque|Monaco|monégasque
MN|Mongolia|Mongolian|Mongolie|mongol
ME|Montenegro|Montenegrin|Monténégro|monténégrin
MA|Morocco|Moroccan|Maroc|marocain
MZ|Mozambique|Mozambican|Mozambique|mozambicain
MM|Myanmar/Burma|Burmese|Myanmar/Birmanie|birman
NA|Namibia|Namibian|Namibie|namibien
NR|Nauru|Nauruan|Nauru|nauruan
NP|Nepal|Nepali/Nepalese|Népal|népalais
NL|Netherlands|Dutch|Pays-Bas|néerlandais
NZ|New Zealand|New Zealander|Nouvelle-Zélande|néo-zélandais
NI|Nicaragua|Nicaraguan|Nicaragua|nicaraguayen
NE|Niger|Nigerien|Niger|nigérien
NG|Nigeria|Nigerian|Nigeria|nigérian
KP|North Korea|North Korean|Corée du Nord|nord-coréen
MK|North Macedonia|Macedonian|Macédoine du Nord|macédonien
NO|Norway|Norwegian|Norvège|norvégien
OM|Oman|Omani|Oman|omanais
PK|Pakistan|Pakistani|Pakistan|pakistanais
PW|Palau|Palauan|Palaos|palaosien
PA|Panama|Panamanian|Panama|panaméen
PG|Papua New Guinea|Papua New Guinean|Papouasie-Nouvelle-Guinée|papouan-néo-guinéen
PY|Paraguay|Paraguayan|Paraguay|paraguayen
PE|Peru|Peruvian|Pérou|péruvien
PH|Philippines|Filipino/Philippine|Philippines|philippin
PL|Poland|Polish|Pologne|polonais
PT|Portugal|Portuguese|Portugal|portugais
QA|Qatar|Qatari|Qatar|qatarien
KR|South Korea|South Korean|Corée du Sud|sud-coréen
RO|Romania|Romanian|Roumanie|roumain
RU|Russia|Russian|Russie|russe
RW|Rwanda|Rwandan|Rwanda|rwandais
KN|Saint Kitts and Nevis|Kittitian|Saint-Christophe-et-Niévès|christophien
LC|Saint Lucia|Saint Lucian|Sainte-Lucie|saint-lucien
VC|Saint Vincent and the Grenadines|Vincentian|Saint-Vincent-et-les-Grenadines|vincentais
WS|Samoa|Samoan|Samoa|samoan
SM|San Marino|Sammarinese|Saint-Marin|saint-marinais
ST|Sao Tome and Principe|Santomean|Sao Tomé-et-Principe|santoméen
SA|Saudi Arabia|Saudi|Arabie saoudite|saoudien
SN|Senegal|Senegalese|Sénégal|sénégalais
RS|Serbia|Serbian|Serbie|serbe
SC|Seychelles|Seychellois|Seychelles|seychellois
SL|Sierra Leone|Sierra Leonean|Sierra Leone|sierra-léonais
SG|Singapore|Singaporean|Singapour|singapourien
SK|Slovakia|Slovak|Slovaquie|slovaque
SI|Slovenia|Slovenian/Slovene|Slovénie|slovène
SB|Solomon Islands|Solomon Islander|Îles Salomon|salomonais
SO|Somalia|Somali|Somalie|somalien
ZA|South Africa|South African|Afrique du Sud|sud-africain
SS|South Sudan|South Sudanese|Soudan du Sud|sud-soudanais
ES|Spain|Spanish|Espagne|espagnol
LK|Sri Lanka|Sri Lankan|Sri Lanka|sri-lankais
SD|Sudan|Sudanese|Soudan|soudanais
SR|Suriname|Surinamese|Suriname|surinamais
SE|Sweden|Swedish|Suède|suédois
CH|Switzerland|Swiss|Suisse|suisse
SY|Syria|Syrian|Syrie|syrien
TJ|Tajikistan|Tajik|Tadjikistan|tadjik
TZ|Tanzania|Tanzanian|Tanzanie|tanzanien
TH|Thailand|Thai|Thaïlande|thaïlandais
TL|Timor-Leste/East Timor|Timorese|Timor oriental|timorais
TG|Togo|Togolese|Togo|togolais
TO|Tonga|Tongan|Tonga|tongien
TT|Trinidad and Tobago|Trinidadian|Trinité-et-Tobago|trinidadien
TN|Tunisia|Tunisian|Tunisie|tunisien
TR|Türkiye/Turkey|Turkish|Turquie|turc
TM|Turkmenistan|Turkmen|Turkménistan|turkmène
TV|Tuvalu|Tuvaluan|Tuvalu|tuvaluan
UG|Uganda|Ugandan|Ouganda|ougandais
UA|Ukraine|Ukrainian|Ukraine|ukrainien
AE|United Arab Emirates|Emirati|Émirats arabes unis|émirien
GB|United Kingdom/UK/Great Britain|British|Royaume-Uni|britannique
US|United States/USA/United States of America|American|États-Unis|américain
UY|Uruguay|Uruguayan|Uruguay|uruguayen
UZ|Uzbekistan|Uzbek|Ouzbékistan|ouzbek
VU|Vanuatu|Ni-Vanuatu|Vanuatu|vanuatais
VE|Venezuela|Venezuelan|Venezuela|vénézuélien
VN|Viet Nam/Vietnam|Vietnamese|Viêt Nam/Vietnam|vietnamien
YE|Yemen|Yemeni|Yémen|yéménite
ZM|Zambia|Zambian|Zambie|zambien
ZW|Zimbabwe|Zimbabwean|Zimbabwe|zimbabwéen
"""
# Feminine forms of French adjectives that the rules below do not give
_FEMININE = {"grec": "grecque", "turc": "turque"}
# German names of the country of a work permit in an ad (Swiss ads in German); other languages: not read
_GERMAN = {"CH": ("schweiz", "schweizer", "schweizerische", "schweizerischer")}

UN_MEMBERS = frozenset(line.split("|")[0] for line in _TABLE.strip().splitlines())
ITU_MEMBERS = UN_MEMBERS | {"VA"}                  # the Holy See is a member of the ITU, not of the UN
EU_MEMBERS = frozenset("AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE".split())
EFTA_MEMBERS = frozenset("IS LI NO CH".split())
EEA_MEMBERS = EU_MEMBERS | {"IS", "LI", "NO"}
# CERN: member states, then associate member states (including those in the pre-stage to membership). Only
# the ones certain at the time of writing: a missing one keeps the condition to check
CERN_MEMBERS = frozenset("AT BE BG CZ DK EE FI FR DE GR HU IL IT NL NO PL PT RO RS SK SI ES SE CH GB".split())
CERN_ASSOCIATES = frozenset("BR HR CY IN LV LT PK TR UA".split())


def _feminine(adjective: str) -> set[str]:
    if adjective in _FEMININE:
        return {_FEMININE[adjective]}
    if adjective.endswith("e"):
        return set()
    if adjective.endswith(("ien", "een", "on")):
        return {adjective + "ne"}
    return {adjective + "e"}


def _key(text: str) -> str:
    return fold(text.replace("’", "'"), spaces=True)


def _words() -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """(nationality words: names and adjectives, EN and FR, feminine forms; country words for an ad: the
    same, without the words that are also common words) -> ISO codes."""
    words: dict[str, set[str]] = {}
    for line in _TABLE.strip().splitlines():
        code, *columns = line.split("|")
        names = {_key(name) for column in columns for name in column.split("/")}
        names |= {form for name in list(names) for form in _feminine(name) if name in
                  {_key(adjective) for adjective in columns[3].split("/")}}
        names |= set(_GERMAN.get(code, ()))
        for name in names:
            words.setdefault(name, set()).add(code)
    in_ads = {word: codes for word, codes in words.items() if word not in {"chad", "jordan", "georgia", "guinea"}}
    return words, in_ads


NATIONALITY_WORDS, _AD_WORDS = _words()
_AD_PATTERN = re.compile(r"\b(" + "|".join(re.escape(w) for w in sorted(_AD_WORDS, key=len, reverse=True)) + r")\b")


def codes(names: list[str] | None) -> set[str]:
    """The ISO codes of nationality or country names of the profile ("suisse", "française", "French");
    a name not recognised gives none."""
    return set().union(*(NATIONALITY_WORDS.get(_key(name), set()) for name in names or []))


def named(text: str) -> set[str]:
    """The ISO codes of the countries a text of an ad names (names and adjectives, EN and FR)."""
    return set().union(*(_AD_WORDS[word] for word in _AD_PATTERN.findall(_key(text))))
