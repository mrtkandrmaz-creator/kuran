"""Kur'an Öğreniyorum: tek dosyalık Streamlit uygulaması.

Çalıştırma:  streamlit run app.py
"""
import base64
import copy
import json
import random
import re
import time
from datetime import date, datetime, timedelta
from math import asin, atan2, cos, degrees, radians, sin, sqrt
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st


# ======================================================================
# utils.py
# ======================================================================
# Ortak yardımcılar: ilerleme kaydı, API çağrıları, Arapça metin gösterimi.


API = "https://api.alquran.cloud/v1"
GH_ARALIK = 15  # sık değişen zikir sayımı için GitHub'a en az bu kadar saniyede bir yaz


# ---------- İlerleme kaydı ----------
# Yerel dosya her zaman yazılır. GitHub ayarlıysa (secrets) ilerleme ayrıca depodaki
# "veri" dalına progress/<profil>.json olarak kaydedilir ve açılışta oradan okunur.
def _profil() -> str:
    ad = str(st.session_state.get("profil", "ben")).lower()
    return re.sub(r"[^a-z0-9_-]", "", ad)[:30] or "ben"


def _yerel(profil: str) -> Path:
    return Path(__file__).parent / ("progress.json" if profil == "ben" else f"progress_{profil}.json")


def _gh():
    try:
        c = {"token": st.secrets["GITHUB_TOKEN"], "repo": st.secrets["GITHUB_REPO"]}
    except Exception:
        return None
    try:
        c["branch"] = st.secrets["GITHUB_BRANCH"]
    except Exception:
        c["branch"] = "veri"
    return c


def _gh_url(c, yol=""):
    return f"https://api.github.com/repos/{c['repo']}" + (f"/{yol}" if yol else "")


def _gh_h(c):
    return {"Authorization": f"Bearer {c['token']}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}


def _gh_dal_hazirla(c):
    r = requests.get(_gh_url(c, f"git/ref/heads/{c['branch']}"), headers=_gh_h(c), timeout=15)
    if r.status_code == 200:
        return
    if r.status_code != 404:
        r.raise_for_status()
    depo = requests.get(_gh_url(c), headers=_gh_h(c), timeout=15)
    depo.raise_for_status()
    ana = depo.json()["default_branch"]
    ref = requests.get(_gh_url(c, f"git/ref/heads/{ana}"), headers=_gh_h(c), timeout=15)
    ref.raise_for_status()
    p = requests.post(
        _gh_url(c, "git/refs"), headers=_gh_h(c), timeout=15,
        json={"ref": f"refs/heads/{c['branch']}", "sha": ref.json()["object"]["sha"]},
    )
    p.raise_for_status()


def _gh_oku(c, profil):
    r = requests.get(_gh_url(c, f"contents/progress/{profil}.json"), headers=_gh_h(c), params={"ref": c["branch"]}, timeout=15)
    if r.status_code == 404:
        return {}, None
    r.raise_for_status()
    j = r.json()
    return json.loads(base64.b64decode(j["content"]).decode("utf-8")), j["sha"]


def _gh_yaz(c, profil, veri, sha):
    _gh_dal_hazirla(c)
    yol = _gh_url(c, f"contents/progress/{profil}.json")
    govde = {
        "message": f"ilerleme: {profil}",
        "content": base64.b64encode(json.dumps(veri, ensure_ascii=False, indent=2).encode("utf-8")).decode(),
        "branch": c["branch"],
    }
    if sha:
        govde["sha"] = sha
    r = requests.put(yol, headers=_gh_h(c), json=govde, timeout=20)
    if r.status_code in (409, 422):  # sha eskimiş: güncelini alıp son yazan kazanır
        _, yeni_sha = _gh_oku(c, profil)
        if yeni_sha:
            govde["sha"] = yeni_sha
        r = requests.put(yol, headers=_gh_h(c), json=govde, timeout=20)
    r.raise_for_status()
    return r.json()["content"]["sha"]


def _yukle() -> dict:
    ss = st.session_state
    p = _profil()
    if ss.get("_prog_profil") == p and "_prog" in ss:
        return ss["_prog"]
    veri, sha, durum = {}, None, "yerel"
    c = _gh()
    if c:
        try:
            veri, sha = _gh_oku(c, p)
            durum = "bulut"
        except Exception as e:
            durum = "hata"
            ss["_prog_hata"] = str(e)[:150]
    if durum != "bulut":
        try:
            veri = json.loads(_yerel(p).read_text(encoding="utf-8"))
        except Exception:
            veri = {}
    ss["_prog"] = veri
    ss["_prog_profil"] = p
    ss["_prog_sha"] = sha
    ss["_prog_durum"] = durum
    ss["_prog_kirli"] = False
    ss["_prog_son"] = 0.0
    return veri


def kaydet_bulut() -> bool:
    """Bekleyen değişiklikleri GitHub'a yazar."""
    ss = st.session_state
    c = _gh()
    if not c or ss.get("_prog_durum") != "bulut" or not ss.get("_prog_kirli"):
        return False
    try:
        ss["_prog_sha"] = _gh_yaz(c, ss["_prog_profil"], ss["_prog"], ss.get("_prog_sha"))
        ss["_prog_kirli"] = False
        ss["_prog_son"] = time.time()
        ss["_prog_yaz_hata"] = ""
        return True
    except Exception as e:
        ss["_prog_yaz_hata"] = str(e)[:150]
        return False


def get_prog(key: str, default=None):
    return copy.deepcopy(_yukle().get(key, default))


def set_prog(key: str, value) -> None:
    ss = st.session_state
    veri = _yukle()
    veri[key] = value
    try:
        _yerel(ss["_prog_profil"]).write_text(json.dumps(veri, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
    ss["_prog_kirli"] = True
    if key == "zikir" and time.time() - ss.get("_prog_son", 0) < GH_ARALIK:
        return
    kaydet_bulut()


def today() -> str:
    return date.today().isoformat()


# ---------- API ----------
@st.cache_data(ttl=60 * 60 * 24, show_spinner=False)
def api_get(path: str) -> dict:
    r = requests.get(f"{API}{path}", timeout=20)
    r.raise_for_status()
    return r.json()["data"]


@st.cache_data(ttl=60 * 30, show_spinner=False)
def get_json(url: str, params: tuple = ()) -> dict:
    r = requests.get(url, params=dict(params), timeout=20)
    r.raise_for_status()
    return r.json()


# ---------- Gösterim ----------
def arabic(text: str, size: float = 2.0, center: bool = False) -> None:
    align = "center" if center else "right"
    st.markdown(
        f'<div class="ar" style="font-size:{size}rem;text-align:{align}">{text}</div>',
        unsafe_allow_html=True,
    )


def dua_block(title: str, ar: str, okunus: str, anlam: str, size: float = 1.8) -> None:
    with st.container(border=True):
        st.markdown(f"**{title}**")
        arabic(ar, size)
        st.markdown(f"*Okunuşu:* {okunus}")
        st.markdown(f"*Anlamı:* {anlam}")


# Besmele, ayet 1'in başında geliyorsa ayrı gösterilir
def strip_bismillah(text: str, surah_no: int, ayah_in_surah: int) -> str:
    if ayah_in_surah == 1 and surah_no not in (1, 9):
        parts = text.split()
        if len(parts) > 4:
            return " ".join(parts[4:])
    return text


# ======================================================================
# data/harfler.py
# ======================================================================
# Elifba verileri: (harf, ad, ses, kalın mı, ipucu)

HARFLER = [
    ("ا", "Elif", "'", False, "Hemze taşıyıcısıdır. Harekeyle birlikte a, i, u gibi okunur."),
    ("ب", "Be", "b", False, ""),
    ("ت", "Te", "t", False, ""),
    ("ث", "Se", "s", False, "Dil ucu üst dişlerin arasına hafifçe çıkarılarak okunur (İngilizce 'think')."),
    ("ج", "Cim", "c", False, ""),
    ("ح", "Ha", "h", False, "Boğazın ortasından, nefes verir gibi hırıltısız okunur. Türkçedeki h'den daha derindir."),
    ("خ", "Hı", "h", True, "Gırtlaktan, hırıltılı çıkar; Almanca 'Bach' sesine benzer."),
    ("د", "Dal", "d", False, ""),
    ("ذ", "Zel", "z", False, "Dil ucu dişlerin arasındadır (İngilizce 'this')."),
    ("ر", "Ra", "r", False, ""),
    ("ز", "Ze", "z", False, ""),
    ("س", "Sin", "s", False, ""),
    ("ش", "Şın", "ş", False, ""),
    ("ص", "Sad", "s", True, "Kalın okunan s'dir, ağız dolu ses çıkar."),
    ("ض", "Dad", "d", True, "Kalın okunan d'dir; dilin yan kenarı üst azı dişlerine değer."),
    ("ط", "Tı", "t", True, "Kalın okunan t'dir."),
    ("ظ", "Zı", "z", True, "Kalın okunan zel'dir, dil dişlerin arasındadır."),
    ("ع", "Ayn", "'", False, "Boğazın derininden çıkan sestir, Türkçede karşılığı yoktur. Hocadan dinleyerek öğrenin."),
    ("غ", "Gayn", "g", True, "Gargara yapar gibi boğazdan, Fransızca 'r' sesine yakın okunur."),
    ("ف", "Fe", "f", False, ""),
    ("ق", "Kaf", "k", True, "Dilin arkasından, boğaza yakın yerden çıkan kalın k'dir."),
    ("ك", "Kef", "k", False, "İnce k'dir."),
    ("ل", "Lam", "l", False, ""),
    ("م", "Mim", "m", False, ""),
    ("ن", "Nun", "n", False, ""),
    ("ه", "He", "h", False, "Nefes verir gibi hafif h."),
    ("و", "Vav", "v", False, "Harekesiz uzatma harfi olduğunda 'u' gibi uzatılır."),
    ("ي", "Ye", "y", False, "Harekesiz uzatma harfi olduğunda 'i' gibi uzatılır."),
]

# Kendinden sonraki harfe bağlanmayan harfler
BAGLANMAZ = set("ادذرزو")

TATWEEL = "ـ"


def sekiller(h: str):
    """(ayrı, başta, ortada, sonda)"""
    if h in BAGLANMAZ:
        return h, h, TATWEEL + h, TATWEEL + h
    return h, h + TATWEEL, TATWEEL + h + TATWEEL, TATWEEL + h


# Harekeler: (işaret, ad, okunuş, açıklama)
HAREKELER = [
    ("َ", "Üstün", "e / a", "Harfin üstüne konur. Kısa 'e' (kalın harflerde 'a') sesi verir."),
    ("ِ", "Esre", "i / ı", "Harfin altına konur. Kısa 'i' (kalın harflerde 'ı') sesi verir."),
    ("ُ", "Ötre", "u", "Harfin üstüne konan küçük vav gibi işarettir. Kısa 'u' sesi verir."),
    ("ْ", "Cezm", "(sessiz)", "Harfin ünsüz okunduğunu, sesli çıkarılmadığını gösterir."),
    ("ّ", "Şedde", "(çift harf)", "Harfin iki kez, vurgulu okunacağını gösterir."),
    ("ً", "Tenvin (ᵃn)", "-en / -an", "Kelime sonunda 'an' sesi verir."),
    ("ٍ", "Tenvin (ⁱn)", "-in", "Kelime sonunda 'in' sesi verir."),
    ("ٌ", "Tenvin (ᵘn)", "-un", "Kelime sonunda 'un' sesi verir."),
    ("ٰ", "Dik üstün", "â", "Küçük dik elif; sesi uzatır (med)."),
    ("ٓ", "Med", "uzatma", "Sesin uzun okunacağını gösterir."),
]


# ======================================================================
# data/esma.py
# ======================================================================
# Esmâ-ül Hüsnâ: (Arapça, okunuş, anlam). Sıra numarası liste sırasıdır.

ESMA = [
    ("الله", "Allah", "Bütün güzel isimlerin sahibi, ibadete layık tek ilah"),
    ("الرحمن", "Er-Rahmân", "Dünyada bütün yaratılmışlara merhamet eden"),
    ("الرحيم", "Er-Rahîm", "Âhirette müminlere merhamet eden"),
    ("الملك", "El-Melik", "Mülkün ve her şeyin gerçek sahibi"),
    ("القدوس", "El-Kuddûs", "Her türlü eksiklikten uzak, pek mukaddes"),
    ("السلام", "Es-Selâm", "Esenlik veren, her türlü ayıp ve eksiklikten uzak"),
    ("المؤمن", "El-Mü'min", "Güven veren, emniyet bahşeden"),
    ("المهيمن", "El-Müheymin", "Her şeyi gözetip koruyan"),
    ("العزيز", "El-Azîz", "İzzet sahibi, mağlup edilemeyen"),
    ("الجبار", "El-Cebbâr", "Dilediğini yaptıran, her şeye hükmeden"),
    ("المتكبر", "El-Mütekebbir", "Büyüklükte eşi olmayan"),
    ("الخالق", "El-Hâlık", "Yaratan"),
    ("البارئ", "El-Bâri'", "Yoktan var eden, yarattıklarını uyumlu kılan"),
    ("المصور", "El-Musavvir", "Her şeye şekil ve suret veren"),
    ("الغفار", "El-Gaffâr", "Günahları çok çok bağışlayan"),
    ("القهار", "El-Kahhâr", "Her şeye galip gelen"),
    ("الوهاب", "El-Vehhâb", "Karşılıksız çok ihsan eden"),
    ("الرزاق", "Er-Rezzâk", "Rızık veren"),
    ("الفتاح", "El-Fettâh", "Hayır ve rahmet kapılarını açan"),
    ("العليم", "El-Alîm", "Her şeyi bilen"),
    ("القابض", "El-Kâbıd", "Dilediğine rızkı daraltan, tutan"),
    ("الباسط", "El-Bâsıt", "Dilediğine rızkı genişleten"),
    ("الخافض", "El-Hâfıd", "Alçaltan"),
    ("الرافع", "Er-Râfi'", "Yükselten"),
    ("المعز", "El-Mu'izz", "İzzet veren"),
    ("المذل", "El-Müzill", "Zillete düşüren"),
    ("السميع", "Es-Semî'", "Her şeyi işiten"),
    ("البصير", "El-Basîr", "Her şeyi gören"),
    ("الحكم", "El-Hakem", "Hüküm veren, hakkı yerine getiren"),
    ("العدل", "El-Adl", "Mutlak adalet sahibi"),
    ("اللطيف", "El-Latîf", "Lütuf sahibi, en ince işleri bilen"),
    ("الخبير", "El-Habîr", "Her şeyden haberdar"),
    ("الحليم", "El-Halîm", "Cezada acele etmeyen, yumuşak davranan"),
    ("العظيم", "El-Azîm", "Pek yüce, azamet sahibi"),
    ("الغفور", "El-Gafûr", "Çok bağışlayan"),
    ("الشكور", "Eş-Şekûr", "Az amele çok karşılık veren"),
    ("العلي", "El-Aliyy", "Yüceler yücesi"),
    ("الكبير", "El-Kebîr", "Büyüklükte sonsuz olan"),
    ("الحفيظ", "El-Hafîz", "Koruyan, gözeten"),
    ("المقيت", "El-Mukît", "Her yaratığın rızkını veren, her şeye gücü yeten"),
    ("الحسيب", "El-Hasîb", "Kulların hesabını gören, kullarına yeten"),
    ("الجليل", "El-Celîl", "Celal ve azamet sahibi"),
    ("الكريم", "El-Kerîm", "Çok cömert, kerem sahibi"),
    ("الرقيب", "Er-Rakîb", "Her şeyi gözeten"),
    ("المجيب", "El-Mucîb", "Dualara karşılık veren"),
    ("الواسع", "El-Vâsi'", "İlmi ve rahmeti geniş olan"),
    ("الحكيم", "El-Hakîm", "Her işi hikmetle yapan"),
    ("الودود", "El-Vedûd", "Kullarını seven, sevilmeye layık olan"),
    ("المجيد", "El-Mecîd", "Şanı yüce, ikramı bol"),
    ("الباعث", "El-Bâis", "Ölüleri dirilten"),
    ("الشهيد", "Eş-Şehîd", "Her şeye şahit olan"),
    ("الحق", "El-Hak", "Varlığı gerçek ve değişmez olan"),
    ("الوكيل", "El-Vekîl", "Kendisine güvenilen, işleri üstlenen"),
    ("القوي", "El-Kaviyy", "Kudret sahibi"),
    ("المتين", "El-Metîn", "Çok sağlam, çok güçlü"),
    ("الولي", "El-Veliyy", "Müminlerin dostu ve yardımcısı"),
    ("الحميد", "El-Hamîd", "Övülmeye layık olan"),
    ("المحصي", "El-Muhsî", "Her şeyi sayan, ilmiyle kuşatan"),
    ("المبدئ", "El-Mübdi'", "Her şeyi örneksiz yaratan"),
    ("المعيد", "El-Mu'îd", "Yarattıklarını yeniden yaratan"),
    ("المحيي", "El-Muhyî", "Hayat veren"),
    ("المميت", "El-Mümît", "Öldüren"),
    ("الحي", "El-Hayy", "Ezelî ve ebedî hayat sahibi"),
    ("القيوم", "El-Kayyûm", "Her şeyi ayakta tutan"),
    ("الواجد", "El-Vâcid", "İstediğini bulan, hiçbir şeye muhtaç olmayan"),
    ("الماجد", "El-Mâcid", "Şanı büyük, şerefi yüce"),
    ("الواحد", "El-Vâhid", "Zatında ve sıfatlarında bir olan"),
    ("الصمد", "Es-Samed", "Hiçbir şeye muhtaç olmayan, herkesin kendisine muhtaç olduğu"),
    ("القادر", "El-Kâdir", "Her şeye gücü yeten"),
    ("المقتدر", "El-Muktedir", "Kudretini diledikçe kullanan"),
    ("المقدم", "El-Mukaddim", "Dilediğini öne alan"),
    ("المؤخر", "El-Muahhir", "Dilediğini geriye bırakan"),
    ("الأول", "El-Evvel", "Başlangıcı olmayan"),
    ("الآخر", "El-Âhir", "Sonu olmayan"),
    ("الظاهر", "Ez-Zâhir", "Varlığı apaçık olan"),
    ("الباطن", "El-Bâtın", "Zatının mahiyeti kavranamayan"),
    ("الوالي", "El-Vâlî", "Bütün kâinatı idare eden"),
    ("المتعالي", "El-Müteâlî", "Pek yüce, her şeyden üstün"),
    ("البر", "El-Berr", "İyilik ve ihsanı bol"),
    ("التواب", "Et-Tevvâb", "Tövbeleri kabul eden"),
    ("المنتقم", "El-Müntakım", "Zalimleri cezalandıran"),
    ("العفو", "El-Afüvv", "Affı çok olan"),
    ("الرؤوف", "Er-Raûf", "Çok şefkatli"),
    ("مالك الملك", "Mâlikü'l-Mülk", "Mülkün sahibi"),
    ("ذو الجلال والإكرام", "Zü'l-Celâli ve'l-İkrâm", "Celal ve ikram sahibi"),
    ("المقسط", "El-Muksit", "Adaletle hükmeden"),
    ("الجامع", "El-Câmi'", "Dilediğini bir araya getiren"),
    ("الغني", "El-Ganiyy", "Hiçbir şeye ihtiyacı olmayan, zengin olan"),
    ("المغني", "El-Mugnî", "Dilediğini zengin eden"),
    ("المانع", "El-Mâni'", "Dilediğini engelleyen, koruyan"),
    ("الضار", "Ed-Dârr", "Hikmetiyle zarar veren"),
    ("النافع", "En-Nâfi'", "Fayda veren"),
    ("النور", "En-Nûr", "Kâinatı aydınlatan, hidayet nuru veren"),
    ("الهادي", "El-Hâdî", "Hidayet veren, doğru yolu gösteren"),
    ("البديع", "El-Bedî'", "Eşsiz yaratan"),
    ("الباقي", "El-Bâkî", "Varlığı sonsuz olan"),
    ("الوارث", "El-Vâris", "Her şeyin asıl sahibi"),
    ("الرشيد", "Er-Reşîd", "Doğru yolu gösteren"),
    ("الصبور", "Es-Sabûr", "Çok sabırlı"),
]


# ======================================================================
# data/ibadet.py
# ======================================================================
# Zikir, dua ve umre içerikleri. (Arapça, okunuş, anlam)

# ---------- Zikirler ----------
ZIKIRLER = [
    ("Sübhânallah", "سبحان الله", "Sübhânallah", "Allah her türlü eksiklikten uzaktır.", 33),
    ("Elhamdülillah", "الحمد لله", "Elhamdülillâh", "Hamd Allah'a mahsustur.", 33),
    ("Allahu Ekber", "الله أكبر", "Allâhu Ekber", "Allah en büyüktür.", 33),
    ("Lâ ilâhe illallah", "لا إله إلا الله", "Lâ ilâhe illallâh", "Allah'tan başka ilah yoktur.", 100),
    ("Estağfirullah", "أستغفر الله", "Estağfirullâh", "Allah'tan bağışlanma dilerim.", 100),
    ("Salavat", "اللهم صل على سيدنا محمد", "Allâhümme salli alâ seyyidinâ Muhammed", "Allah'ım, efendimiz Muhammed'e salât eyle.", 100),
    ("Lâ havle", "لا حول ولا قوة إلا بالله", "Lâ havle ve lâ kuvvete illâ billâh", "Güç ve kuvvet ancak Allah'ladır.", 100),
    ("Hasbünallah", "حسبنا الله ونعم الوكيل", "Hasbünallâhü ve ni'mel vekîl", "Allah bize yeter, O ne güzel vekildir.", 100),
    ("Sübhânallahi ve bihamdih", "سبحان الله وبحمده سبحان الله العظيم", "Sübhânallâhi ve bihamdihî, sübhânallâhil azîm", "Allah'ı hamd ile tesbih ederim; yüce Allah eksikliklerden uzaktır.", 100),
]

TESBIHAT = (
    "Namazdan sonra yaygın tesbihat: 33 Sübhânallah, 33 Elhamdülillah, 33 Allahu Ekber; "
    "ardından 'Lâ ilâhe illallâhü vahdehû lâ şerîke leh, lehü'l-mülkü ve lehü'l-hamdü ve hüve alâ külli şey'in kadîr' ile 100'ü tamamlama."
)

# ---------- Günlük dualar ----------
DUALAR = [
    ("Uykudan uyanınca", "الحمد لله الذي أحيانا بعد ما أماتنا وإليه النشور",
     "Elhamdülillâhillezî ahyânâ ba'de mâ emâtenâ ve ileyhin-nüşûr.",
     "Bizi öldürdükten sonra dirilten Allah'a hamd olsun. Dönüş O'nadır."),
    ("Uyumadan önce", "باسمك اللهم أموت وأحيا",
     "Bismikellâhümme emûtü ve ahyâ.",
     "Allah'ım, senin adınla ölür (uyur), senin adınla dirilirim (uyanırım)."),
    ("Yemekten önce", "بسم الله",
     "Bismillâh.", "Allah'ın adıyla."),
    ("Yemekten sonra", "الحمد لله الذي أطعمنا وسقانا وجعلنا مسلمين",
     "Elhamdülillâhillezî et'amenâ ve sekânâ ve cealenâ müslimîn.",
     "Bizi yediren, içiren ve Müslüman kılan Allah'a hamd olsun."),
    ("Evden çıkarken", "بسم الله توكلت على الله لا حول ولا قوة إلا بالله",
     "Bismillâhi tevekkeltü alallâh, lâ havle ve lâ kuvvete illâ billâh.",
     "Allah'ın adıyla, Allah'a tevekkül ettim. Güç ve kuvvet ancak Allah'ladır."),
    ("Dünya ve âhiret iyiliği için", "ربنا آتنا في الدنيا حسنة وفي الآخرة حسنة وقنا عذاب النار",
     "Rabbenâ âtinâ fid-dünyâ haseneten ve fil-âhirati haseneten ve kınâ azâben-nâr.",
     "Rabbimiz! Bize dünyada da iyilik ver, âhirette de iyilik ver ve bizi ateş azabından koru. (Bakara, 201)"),
    ("İlim artması için", "رب زدني علما",
     "Rabbi zidnî ilmâ.", "Rabbim! İlmimi artır. (Tâhâ, 114)"),
    ("Sıkıntıda kolaylık için", "رب اشرح لي صدري ويسر لي أمري",
     "Rabbişrah lî sadrî ve yessir lî emrî.",
     "Rabbim! Gönlüme genişlik ver ve işimi kolaylaştır. (Tâhâ, 25-26)"),
    ("Bağışlanma için", "ربنا ظلمنا أنفسنا وإن لم تغفر لنا وترحمنا لنكونن من الخاسرين",
     "Rabbenâ zalemnâ enfüsenâ ve in lem tagfir lenâ ve terhamnâ lenekûnenne minel hâsirîn.",
     "Rabbimiz! Kendimize zulmettik. Bizi bağışlamaz ve bize merhamet etmezsen kesinlikle ziyana uğrayanlardan oluruz. (A'râf, 23)"),
]

# ---------- Umre ----------
UMRE_ADIMLAR = [
    ("İhram", "Miykat sınırına gelmeden ya da orada boy abdesti alınır, erkekler dikişsiz iki parça ihram giyer, kadınlar normal İslami kıyafetlerini giyer. İki rekât ihram namazı kılınır ve umre niyeti yapılır."),
    ("Niyet ve Telbiye", "Umre niyeti edilir, ardından telbiye getirilir. Telbiye, Mescid-i Haram'a girene kadar sık sık tekrarlanır."),
    ("Tavaf", "Hacer-i Esved hizasından başlayarak Kâbe'nin etrafında, Kâbe sol tarafta kalacak şekilde 7 şavt dönülür. Erkekler ilk üç şavtta omuzlarını açar ve hızlı yürür (remel), kalan dört şavtta normal yürür."),
    ("Tavaf namazı", "Tavaf bitince, mümkünse Makam-ı İbrahim'in gerisinde (kalabalıksa uygun bir yerde) iki rekât tavaf namazı kılınır."),
    ("Zemzem", "Doyuncaya kadar zemzem içilir ve dua edilir."),
    ("Sa'y", "Safa tepesinden başlayıp Merve'de biten 7 gidiş-geliş yapılır. Yeşil işaretli bölümde erkekler hızlı yürür."),
    ("Tıraş", "Erkekler saçlarını kısaltır veya tamamen kazıtır; kadınlar saçlarının ucundan bir parmak ucu kadarını keser. Böylece umre tamamlanır ve ihramdan çıkılır."),
]

TELBIYE = (
    "لبيك اللهم لبيك لبيك لا شريك لك لبيك إن الحمد والنعمة لك والملك لا شريك لك",
    "Lebbeyk, Allâhümme lebbeyk. Lebbeyke lâ şerîke leke lebbeyk. İnne'l-hamde ve'n-ni'mete leke ve'l-mülk. Lâ şerîke lek.",
    "Buyur Allah'ım, emrine hazırım. Emrine hazırım, ortağın yoktur. Hamd de nimet de mülk de senindir. Senin ortağın yoktur.",
)

UMRE_NIYET = (
    "اللهم إني أريد العمرة فيسرها لي وتقبلها مني",
    "Allâhümme innî ürîdül-umrate fe yessirhâ lî ve tekabbelhâ minnî.",
    "Allah'ım! Umre yapmak istiyorum. Onu bana kolaylaştır ve benden kabul buyur.",
)

TAVAF_DUALARI = [
    ("Tavafa başlarken (Hacer-i Esved hizasında)", "بسم الله والله أكبر",
     "Bismillâhi vallâhü ekber.", "Allah'ın adıyla. Allah en büyüktür."),
    ("Rükn-i Yemânî ile Hacer-i Esved arasında",
     "ربنا آتنا في الدنيا حسنة وفي الآخرة حسنة وقنا عذاب النار",
     "Rabbenâ âtinâ fid-dünyâ haseneten ve fil-âhirati haseneten ve kınâ azâben-nâr.",
     "Rabbimiz! Bize dünyada da iyilik ver, âhirette de iyilik ver ve bizi ateş azabından koru."),
    ("Tavaf boyunca yaygın zikir", "سبحان الله والحمد لله ولا إله إلا الله والله أكبر ولا حول ولا قوة إلا بالله",
     "Sübhânallâhi vel-hamdü lillâhi ve lâ ilâhe illallâhü vallâhü ekber ve lâ havle ve lâ kuvvete illâ billâh.",
     "Allah eksikliklerden uzaktır, hamd Allah'a aittir, Allah'tan başka ilah yoktur, Allah en büyüktür, güç ve kuvvet ancak Allah'ladır."),
    ("Salavat", "اللهم صل على سيدنا محمد وعلى آل سيدنا محمد",
     "Allâhümme salli alâ seyyidinâ Muhammedin ve alâ âli seyyidinâ Muhammed.",
     "Allah'ım, efendimiz Muhammed'e ve ailesine salât eyle."),
    ("Zemzem içerken", "اللهم إني أسألك علما نافعا ورزقا واسعا وشفاء من كل داء",
     "Allâhümme innî es'elüke ilmen nâfi'an ve rızkan vâsi'an ve şifâen min külli dâ'.",
     "Allah'ım! Senden faydalı ilim, bol rızık ve her derde şifa isterim."),
]

TAVAF_NOT = (
    "Tavafta her şavt için okunması şart olan sabit bir dua yoktur. Kişi bildiği dua, zikir ve "
    "Kur'an ayetlerini, anladığı dilde kendi duasını okuyabilir. Yukarıdakiler yaygın olanlardır; "
    "hacı/umre hocanızla ya da Diyanet rehberiyle kontrol etmeniz iyi olur."
)

SAY_DUALARI = [
    ("Safa'ya yaklaşırken (Bakara, 158)", "إن الصفا والمروة من شعائر الله",
     "İnnes-Safâ vel-Mervete min şeâirillâh.", "Safa ile Merve Allah'ın şiarlarındandır."),
    ("Sa'ye başlarken", "أبدأ بما بدأ الله به",
     "Ebdeü bimâ bede'allâhü bih.", "Allah'ın başladığı yerden (Safa'dan) başlıyorum."),
    ("Safa ve Merve'de kıbleye dönüp (3 defa)",
     "لا إله إلا الله وحده لا شريك له له الملك وله الحمد وهو على كل شيء قدير لا إله إلا الله وحده أنجز وعده ونصر عبده وهزم الأحزاب وحده",
     "Lâ ilâhe illallâhü vahdehû lâ şerîke leh, lehü'l-mülkü ve lehü'l-hamdü ve hüve alâ külli şey'in kadîr. Lâ ilâhe illallâhü vahdeh, enceze va'dehû ve nasara abdehû ve hezemel-ahzâbe vahdeh.",
     "Allah'tan başka ilah yoktur; tektir, ortağı yoktur. Mülk O'nundur, hamd O'nadır, O her şeye kadirdir. Sözünü yerine getirdi, kuluna yardım etti ve düşman birliklerini tek başına bozguna uğrattı."),
    ("Yeşil işaretli bölümde yaygın dua", "رب اغفر وارحم إنك أنت الأعز الأكرم",
     "Rabbiğfir verham inneke entel a'azzül ekrem.",
     "Rabbim! Bağışla ve merhamet et. Sen şüphesiz en güçlü ve en cömert olansın."),
]

SAY_NOT = (
    "Sa'y 7 şavttır: Safa → Merve 1, Merve → Safa 2. Safa'dan başlar, Merve'de biter. "
    "Her şavt için sabit bir dua yoktur; dilediğiniz dua ve zikri okuyabilirsiniz."
)

UMRE_KONTROL = [
    "Pasaport ve vize, uçak bileti",
    "Aşı kartı ve sağlık raporu",
    "İhram takımı (erkekler için 2 adet)",
    "Rahat, kolay çıkan terlik veya ayakkabı",
    "Kişisel ilaçlar",
    "Güneş kremi ve şemsiye",
    "Küçük bir dua ve zikir defteri",
    "Doldurulabilir su şişesi",
    "Küçük çanta (tavaf ve sa'y için)",
    "Adaptör ve powerbank",
    "Suudi riyali (nakit)",
    "Ailenin telefon numaraları ve otel adresi",
]

d = SimpleNamespace(**{k: v for k, v in dict(globals()).items() if k.isupper()})


# ======================================================================
# data/rehber.py
# ======================================================================
# Mekke ve Medine gezi rehberi. Koordinatlar yaklaşıktır, harita için kullanılır.

MEKKE = [
    {"ad": "Mescid-i Haram ve Kâbe", "lat": 21.4225, "lon": 39.8262,
     "not": "İslam'ın kıblesi. Umrede tavaf burada yapılır. Hacer-i Esved köşesi tavafın başlangıç noktasıdır.",
     "ipucu": "Kalabalığın az olduğu saatler genelde sabah namazı sonrası ve öğle sıcağıdır."},
    {"ad": "Makâm-ı İbrâhîm", "lat": 21.4224, "lon": 39.8263,
     "not": "Hz. İbrahim'in Kâbe'yi inşa ederken üzerinde durduğu taşın bulunduğu yer. Tavaf namazı mümkünse arkasında kılınır.",
     "ipucu": "Kalabalıkta namaz için başka bir uygun yer seçilebilir, mutlaka orada kılmak şart değildir."},
    {"ad": "Zemzem Kuyusu", "lat": 21.4224, "lon": 39.8265,
     "not": "Hz. Hacer ve İsmail'e ikram edilen mübarek su. Mescid içinde çeşmelerden içilebilir.",
     "ipucu": "İçerken niyet edilir, doyuncaya kadar içilip dua edilir."},
    {"ad": "Safa ve Merve (Mes'a)", "lat": 21.4237, "lon": 39.8277,
     "not": "Sa'y burada yapılır. Mescid-i Haram'a bitişik kapalı ve klimalı bir galeridir.",
     "ipucu": "Yürümekte zorlananlar için tekerlekli sandalye ve elektrikli araç hizmeti vardır."},
    {"ad": "Cennetü'l-Muallâ", "lat": 21.4290, "lon": 39.8318,
     "not": "Hz. Hatice başta olmak üzere Peygamber Efendimiz'in yakınlarının ve sahabenin medfun olduğu kabristan.",
     "ipucu": "Ziyaret saatleri ve kuralları için güncel bilgi alın."},
    {"ad": "Cebel-i Nur (Hira Mağarası)", "lat": 21.4574, "lon": 39.8579,
     "not": "İlk vahyin geldiği Hira Mağarası'nın bulunduğu dağ. Tırmanışı zordur ve yaklaşık 1-2 saat sürer.",
     "ipucu": "Sabah erken saatte, bol su ve rahat ayakkabıyla gidin. Dağa çıkmak ibadet değildir, ziyaret mahiyetindedir."},
    {"ad": "Cebel-i Sevr", "lat": 21.3794, "lon": 39.8581,
     "not": "Hicret sırasında Peygamber Efendimiz ile Hz. Ebû Bekir'in üç gün sığındığı mağaranın bulunduğu dağ.",
     "ipucu": "Tırmanışı zordur. Taksiyle kısa ziyaret tercih edilebilir."},
    {"ad": "Mina", "lat": 21.4133, "lon": 39.8893,
     "not": "Hac günlerinde şeytan taşlama ve konaklama alanı. Umre mevsiminde sakindir.",
     "ipucu": "Hac dışı zamanlarda genelde boştur."},
    {"ad": "Müzdelife", "lat": 21.3880, "lon": 39.9370,
     "not": "Haccın vakfe sonrası geceyi geçirilen mekânı. Hac ibadetinin bir parçasıdır.",
     "ipucu": "Umre için ibadet yeri değildir, ziyaret edilebilir."},
    {"ad": "Arafat", "lat": 21.3549, "lon": 39.9843,
     "not": "Haccın en önemli rüknü olan vakfenin yapıldığı alan. Rahmet Dağı (Cebel-i Rahme) buradadır.",
     "ipucu": "Umre sırasında vakfe yapılmaz; ziyaret amaçlı gidilebilir."},
]

MEDINE = [
    {"ad": "Mescid-i Nebevî", "lat": 24.4672, "lon": 39.6111,
     "not": "Peygamber Efendimiz'in kıldırdığı mescit. Burada kılınan namazın sevabı büyüktür.",
     "ipucu": "Kadınlar ve erkekler için ayrı giriş ve ziyaret saatleri vardır, güncel bilgi alın."},
    {"ad": "Ravza-i Mutahhara", "lat": 24.4672, "lon": 39.6112,
     "not": "Peygamber Efendimiz'in kabri ile minberi arasındaki bölüm. 'Cennet bahçelerinden bir bahçe' olarak anılır.",
     "ipucu": "Ravza ziyareti için Nusuk uygulamasından randevu gerekebilir."},
    {"ad": "Cennetü'l-Bakî", "lat": 24.4673, "lon": 39.6137,
     "not": "Mescid-i Nebevi'nin doğusunda, binlerce sahabenin ve Ehl-i Beyt'in medfun olduğu kabristan.",
     "ipucu": "Giriş saatleri sınırlıdır. Erkekler ve kadınlar farklı zamanlarda ziyaret eder."},
    {"ad": "Kubâ Mescidi", "lat": 24.4394, "lon": 39.6170,
     "not": "İslam'ın ilk mescididir. Hicret sırasında Peygamber Efendimiz inşasına katılmıştır.",
     "ipucu": "Evinde abdest alıp burada iki rekât namaz kılmanın sevabı büyüktür."},
    {"ad": "Kıbleteyn Mescidi", "lat": 24.4849, "lon": 39.5786,
     "not": "Kıble'nin Kudüs'ten Kâbe'ye çevrildiği ayetin nazil olduğu mescit.",
     "ipucu": "Kısa bir ziyaret yeterlidir."},
    {"ad": "Uhud Dağı ve Şehitliği", "lat": 24.5036, "lon": 39.6120,
     "not": "Uhud Savaşı'nın yapıldığı yer. Hz. Hamza başta olmak üzere 70 şehidin medfun olduğu şehitlik buradadır.",
     "ipucu": "Şehitliği ziyaret edip Fatiha okunabilir."},
    {"ad": "Yedi Mescitler (Mesâcid-i Seb'a)", "lat": 24.4800, "lon": 39.5980,
     "not": "Hendek Savaşı sırasında Müslümanların savunma yaptığı bölgedeki mescitler.",
     "ipucu": "Bölge şu an yenilenmiştir. Gidilecekse güncel bilgi alın."},
    {"ad": "Mescid-i Mikat (Zülhuleyfe, Ebyâr-ı Ali)", "lat": 24.4135, "lon": 39.5440,
     "not": "Medine'den Mekke'ye umre için gidenlerin ihrama girdiği mikat yeri.",
     "ipucu": "Medine'de kalıp sonra Mekke'ye gidecekseniz ihramı buradan alırsınız."},
]

ADAB = {
    "mekke": [
        "Kâbe'yi ilk gördüğünüzde dua edin; bu dualar kabul edilen anlardandır.",
        "Tavaf ve sa'y esnasında kalabalıkta kimseyi itmeyin ve sabırlı olun.",
        "Sıcak mevsimde sık sık zemzem içip su ihtiyacınızı giderin.",
        "Mescid-i Haram içinde fotoğraf ve selfie çekimi yasak olabilir veya ibadeti engelleyebilir; kurallara uyun.",
        "Namaz vakitlerinde tavaf alanı kapanabilir; plana namaz saatlerini dâhil edin.",
        "Otelinizin Haram'a mesafesini ve yürüyüş yolunu önceden öğrenin.",
        "Yaşlı ve hasta yakınlarınız için tekerlekli sandalye hizmetini önceden araştırın.",
    ],
    "medine": [
        "Medine ziyaretinde asıl niyet Mescid-i Nebevi'de ibadet etmek ve Peygamber Efendimiz'i ziyaret etmektir.",
        "Ravza ve Peygamber Efendimiz'in kabri yanında alçak sesle konuşun, itişmeyin.",
        "Ziyaret sırasında selam verin: 'es-Selâmü aleyke yâ Resûlallâh'.",
        "Kubâ Mescidi'nde iki rekât namaz kılmak müstehaptır.",
        "Hurma ve Medine'ye özgü hediyelik eşya için çarşıda pazarlık yapabilirsiniz.",
        "Ziyaret saatleri ve randevu kuralları sık değişir; Nusuk uygulamasından güncel bilgi alın.",
    ],
}


# ======================================================================
# data/kuran.py
# ======================================================================
# Cüz başlangıçları ve ezber için kısa sureler.

# (cüz no, başlangıç sure adı, sure no, ayet no)
CUZLER = [
    (1, "Fâtiha", 1, 1), (2, "Bakara", 2, 142), (3, "Bakara", 2, 253),
    (4, "Âl-i İmrân", 3, 93), (5, "Nisâ", 4, 24), (6, "Nisâ", 4, 148),
    (7, "Mâide", 5, 82), (8, "En'âm", 6, 111), (9, "A'râf", 7, 88),
    (10, "Enfâl", 8, 41), (11, "Tevbe", 9, 93), (12, "Hûd", 11, 6),
    (13, "Yûsuf", 12, 53), (14, "Hicr", 15, 1), (15, "İsrâ", 17, 1),
    (16, "Kehf", 18, 75), (17, "Enbiyâ", 21, 1), (18, "Mü'minûn", 23, 1),
    (19, "Furkân", 25, 21), (20, "Neml", 27, 56), (21, "Ankebût", 29, 46),
    (22, "Ahzâb", 33, 31), (23, "Yâsîn", 36, 28), (24, "Zümer", 39, 32),
    (25, "Fussilet", 41, 47), (26, "Ahkâf", 46, 1), (27, "Zâriyât", 51, 31),
    (28, "Mücâdele", 58, 1), (29, "Mülk", 67, 1), (30, "Nebe'", 78, 1),
]

# ezber için kısa sureler: sure no -> ad
KISA_SURELER = {
    1: "Fâtiha", 112: "İhlâs", 113: "Felak", 114: "Nâs", 108: "Kevser",
    110: "Nasr", 109: "Kâfirûn", 111: "Tebbet", 107: "Mâûn", 106: "Kureyş",
    105: "Fîl", 104: "Hümeze", 103: "Asr", 102: "Tekâsür", 101: "Kâria",
    100: "Âdiyât", 99: "Zilzâl", 98: "Beyyine", 97: "Kadir", 96: "Alak",
    95: "Tîn", 94: "İnşirâh", 93: "Duhâ", 92: "Leyl", 91: "Şems",
    90: "Beled", 89: "Fecr", 36: "Yâsîn", 48: "Fetih",
}


# ======================================================================
# modules/ayetler.py
# ======================================================================
# Ayet gösterimi (ortak). Metin ve meal api.alquran.cloud'dan, ses Mişarî Râşid el-Afâsî.


# ----- Okunuş (Arapça -> Türkçe harfli yaklaşık okunuş) -----
_FATHA, _KASRA, _DAMMA = "\u064E", "\u0650", "\u064F"
_SUKUN, _SUKUN2, _SHADDA = "\u0652", "\u06E1", "\u0651"
_TAN_F, _TAN_K, _TAN_D = "\u064B", "\u064D", "\u064C"
_DAGGER, _SMALL_WAW, _SMALL_YA = "\u0670", "\u06E5", "\u06E6"
_SILENT = {"\u06DF", "\u06E0"}
_HAMZALAR = set("ءأإؤئ")
_CONS = {
    "ب": "b", "ت": "t", "ث": "s", "ج": "c", "ح": "h", "خ": "h", "د": "d", "ذ": "z", "ر": "r", "ز": "z",
    "س": "s", "ش": "ş", "ص": "s", "ض": "d", "ط": "t", "ظ": "z", "ع": "'", "غ": "g", "ف": "f", "ق": "k",
    "ك": "k", "ل": "l", "م": "m", "ن": "n", "ه": "h", "و": "v", "ي": "y", "ة": "t",
    "ء": "'", "أ": "'", "إ": "'", "ؤ": "'", "ئ": "'",
}
_THICK = set("خصضطظغق")
_SEMI = set("رعح")
_LETTERS = set(_CONS) | set("اىٱآـ")
_MARKS = {_FATHA, _KASRA, _DAMMA, _SUKUN, _SUKUN2, _SHADDA, _TAN_F, _TAN_K, _TAN_D, _DAGGER, _SMALL_WAW, _SMALL_YA, "\u0653"} | _SILENT
_LONG = {"f": "â", "k": "î", "d": "û"}
# Sûre başındaki harfler (huruf-ı mukattaa) harf adlarıyla okunur
_MUKATTAA = {"يس": "Yâ-sîn", "الم": "Elif-lâm-mîm", "حم": "Hâ-mîm", "طه": "Tâ-hâ"}


def _parse(word):
    ent = []
    for ch in word:
        if ch in _LETTERS:
            ent.append([ch, set()])
        elif ch in _MARKS and ent:
            ent[-1][1].add(_SUKUN if ch == _SUKUN2 else ch)
    return ent


def _kind(m):
    if _TAN_F in m:
        return "tf"
    if _TAN_K in m:
        return "tk"
    if _TAN_D in m:
        return "td"
    if _FATHA in m:
        return "f"
    if _KASRA in m:
        return "k"
    if _DAMMA in m:
        return "d"
    return None


def _kelime(ent, ayet_basi, ayet_sonu):
    out, n = [], len(ent)
    vowpos = None     # son kısa ünlünün out içindeki yeri
    prev = None       # önceki ünsüzün hareke türü
    tanpos = None
    allah_a = False
    bas = True
    i = 0
    while i < n:
        c, m = ent[i]
        # --- vasl elifi ---
        if c == "ٱ":
            if i + 1 < n and ent[i + 1][0] == "ل" and _SHADDA in ent[i + 1][1]:
                out.append(("e" if (i == 0 and ayet_basi) else "") + "l-")
                ent[i + 1][1].discard(_SHADDA)
                i += 1
                prev = None
                continue
            if i + 1 < n and ent[i + 1][0] == "ل":
                n3 = ent[i + 2] if i + 2 < n else None
                if n3 and _SHADDA in n3[1] and n3[0] in "تثدذرزسشصضطظلن":
                    if n3[0] == "ل" and i + 3 < n and ent[i + 3][0] == "ه":
                        out.append("A" if (i == 0 and ayet_basi) else "")
                    else:
                        out.append(("e" if (i == 0 and ayet_basi) else "") + _CONS[n3[0]] + "-")
                        n3[1].discard(_SHADDA)
                else:
                    out.append("el-" if (i == 0 and ayet_basi) else "l-")
                i += 2
                prev = None
                continue
            if i == 0 and ayet_basi:
                nxt = ent[i + 2] if i + 2 < n else None
                out.append("u" if (nxt and _DAMMA in nxt[1]) else "i")
            i += 1
            continue
        # --- elif ---
        if c == "ا":
            if _SILENT & m:
                pass
            elif prev == "f" and vowpos is not None:
                out[vowpos] = "â"
            elif _kind(m) and i == 0:
                out.append({"f": "e", "k": "i", "d": "u"}.get(_kind(m), ""))
            i += 1
            continue
        if c == "آ":
            if prev == "f" and vowpos is not None:
                out[vowpos] = "â"
            else:
                out.append(("" if bas else "'") + "â")
            prev = None
            i += 1
            continue
        if c == "ـ":
            if _DAGGER in m:
                if prev in ("f", "k", "d") and vowpos is not None:
                    out[vowpos] = _LONG[prev]
                else:
                    out.append("â")
            i += 1
            continue
        if c == "ى":
            if prev in ("f", "k") and vowpos is not None and not (_kind(m) or _SHADDA in m):
                out[vowpos] = _LONG[prev]
                i += 1
                continue
        # --- uzatma harfleri ---
        plain = not (m & {_FATHA, _KASRA, _DAMMA, _SUKUN, _SHADDA, _TAN_F, _TAN_K, _TAN_D, _DAGGER})
        if c == "و" and plain and prev == "d" and vowpos is not None and not (_SMALL_WAW in m):
            out[vowpos] = "û"
            i += 1
            continue
        if c == "ي" and plain and prev == "k" and vowpos is not None:
            out[vowpos] = "î"
            i += 1
            continue
        # --- ünsüz ---
        k = _kind(m)
        c0 = _CONS.get(c, "y")
        if c in _HAMZALAR or c == "ع":
            if bas:
                c0 = ""
            elif i == 1 and ent[0][0] in "وف" and _FATHA in ent[0][1] and c in _HAMZALAR:
                out.append(" ")
                c0 = ""
        # Allah: lam + şedde + fetha, ardından he
        if c == "ل" and i > 0 and ent[i - 1][0] in "لٱ" and _SHADDA in m and (k == "f" or _DAGGER in m) and i + 1 < n and ent[i + 1][0] == "ه":
            out.append("llâ")
            bas = False
            vowpos = None
            prev = None
            allah_a = True
            i += 1
            continue
        double = _SHADDA in m and not (i == 0)
        out.append(c0 * 2 if double else c0)
        bas = False
        # sonraki ünsüz kalın mı?
        nxt_thick = False
        for j in range(i + 1, n):
            if ent[j][0] in _CONS:
                nxt_thick = ent[j][0] in _THICK
                break
        base = k[-1] if k else None  # tf -> f
        vow = None
        if k in ("f", "tf") or (k is None and _DAGGER in m):
            if c in _HAMZALAR or c == "ء":
                vow = "e"
            elif c == "ه" and allah_a:
                vow = "a"
            else:
                vow = "a" if (c in _THICK or c in _SEMI or nxt_thick) else "e"
            base = "f"
        elif k in ("k", "tk"):
            vow = "ı" if c in _THICK else "i"
        elif k in ("d", "td"):
            vow = "u" if (c in _THICK or c in _SEMI or c in _HAMZALAR or (c == "ه" and allah_a)) else "ü"
        allah_a = False
        if vow is not None:
            if k and k.startswith("t"):
                out.append(vow + "n")
                tanpos = len(out) - 1
                vowpos = None
            else:
                if _DAGGER in m:
                    vow = "â"
                elif _SMALL_WAW in m:
                    vow = "û"
                elif _SMALL_YA in m:
                    vow = "î"
                out.append(vow)
                vowpos = len(out) - 1
            prev = base if not (k and k.startswith("t")) else k
        else:
            prev = None
            vowpos = None
        i += 1
    if ayet_sonu:
        if tanpos is not None and tanpos == len(out) - 1:
            out.pop()
        elif vowpos is not None and vowpos == len(out) - 1 and out[vowpos] in ("a", "e", "i", "ı", "u", "ü"):
            out.pop()
    return "".join(out)


def okunus(text, sure_no=0, ayet_no=0):
    """Ayetin Arapça metninden Türkçe harflerle yaklaşık okunuş üretir."""
    if sure_no:
        text = strip_bismillah(text, sure_no, ayet_no)
    sade = "".join(ch for ch in text.replace("ٱ", "ا") if ch in _LETTERS)
    if sade in _MUKATTAA:
        return _MUKATTAA[sade]
    kelimeler = text.split()
    parcalar = []
    for wi, w in enumerate(kelimeler):
        ent = _parse(w)
        if not ent:
            continue
        s = _kelime(ent, wi == 0, wi == len(kelimeler) - 1)
        if parcalar and ent[0][0] == "ٱ":
            parcalar[-1] += "'" + s
        else:
            parcalar.append(s)
    r = " ".join(parcalar).replace("  ", " ").strip()
    ilk = "İ" if r[:1] == "i" else r[:1].upper()
    return ilk + r[1:]


@st.cache_data(show_spinner=False)
def okunus_c(text: str, sure_no: int, ayet_no: int) -> str:
    return okunus(text, sure_no, ayet_no)


BESMELE = "بِسْمِ ٱللَّهِ ٱلرَّحْمَٰنِ ٱلرَّحِيمِ"
EDITIONS = "quran-uthmani,tr.diyanet,ar.alafasy"
KARILER = {
    "Abdurrahman es-Sudais (Mescid-i Haram imamı)": "ar.abdurrahmaansudais",
    "Suud eş-Şureym (Mescid-i Haram imamı)": "ar.saoodshuraym",
    "Mahir el-Muaykılî (Mescid-i Haram imamı)": "ar.mahermuaiqly",
    "Mişarî Râşid el-Afâsî": "ar.alafasy",
}
VARSAYILAN_KARI = "ar.alafasy"


def editions(kari: str) -> str:
    return f"quran-uthmani,tr.diyanet,{kari}"


def kari_sec() -> str:
    adlar = list(KARILER)
    kayit = get_prog("kari", adlar[0])
    ix = adlar.index(kayit) if kayit in adlar else 0
    ad = st.selectbox("Okuyan imam", adlar, index=ix, key="kari_sec")
    if ad != kayit:
        set_prog("kari", ad)
    return KARILER[ad]


def ayet_yukle(yol: str, kari: str):
    """Ayet, meal ve seçilen imamın sesini getirir. İmam sesi yoksa Afâsî'ye döner."""
    try:
        return api_get(f"{yol}/editions/{editions(kari)}")
    except Exception:
        if kari == VARSAYILAN_KARI:
            raise
        st.warning("Seçilen imamın sesi şu an alınamadı, Mişarî Râşid el-Afâsî sesi kullanılıyor.")
        return api_get(f"{yol}/editions/{editions(VARSAYILAN_KARI)}")


_OYNATICI = """
<style>
:root{color-scheme:light dark}
body{margin:0;font-family:system-ui,sans-serif;color:#222;background:transparent}
@media (prefers-color-scheme:dark){body{color:#eee}}
.r{display:flex;gap:8px;align-items:center;margin-top:8px;flex-wrap:wrap}
button,select{font:inherit;padding:6px 12px;border-radius:8px;border:1px solid #8886;background:#8881;color:inherit;cursor:pointer}
#lbl{font-weight:700;margin-bottom:6px}
audio{width:100%}
</style>
<div id="lbl"></div>
<audio id="a" controls preload="none"></audio>
<div class="r">
  <button id="p">◀ Önceki ayet</button>
  <button id="n">Sonraki ayet ▶</button>
  <select id="v"><option value="0.75">0.75x</option><option value="1" selected>1x</option><option value="1.25">1.25x</option></select>
</div>
<script>
const D=__DATA__;let i=D.b;const a=document.getElementById('a'),l=document.getElementById('lbl');
function show(auto){a.src=D.u[i];l.textContent=D.l[i]+'  ('+(i+1)+'/'+D.u.length+')';a.playbackRate=+document.getElementById('v').value;if(auto)a.play().catch(()=>{});}
a.onended=()=>{if(i<D.u.length-1){i++;show(true);}};
document.getElementById('p').onclick=()=>{if(i>0){i--;show(true);}};
document.getElementById('n').onclick=()=>{if(i<D.u.length-1){i++;show(true);}};
document.getElementById('v').onchange=e=>{a.playbackRate=+e.target.value;};
a.onplay=()=>{a.playbackRate=+document.getElementById('v').value;};
show(false);
</script>
"""


def oynatici(urls, etiketler, bas=0):
    """Ayet seslerini sırayla çalan basit oynatıcı."""
    import streamlit.components.v1 as components

    veri = json.dumps({"u": urls, "l": etiketler, "b": bas}, ensure_ascii=False).replace("</", "<\\/")
    components.html(_OYNATICI.replace("__DATA__", veri), height=170)


OKUNUS_NOT = (
    "Okunuş, Arapça metinden otomatik üretilen yaklaşık bir yazıya çevirisidir. Med, idgam, ihfâ, kalkale gibi "
    "tecvid kurallarını tam yansıtmaz. Doğru telaffuz için sesi dinleyin ve bir hocadan öğrenin."
)


def _ayet_karti(ar, tr, audio_url, sure_no, ayet_in_sure, sec):
    with st.container(border=True):
        metin = strip_bismillah(ar["text"], sure_no, ayet_in_sure)
        arabic(metin, 2.0)
        if sec["okunus"]:
            st.markdown(f"*{okunus_c(ar['text'], sure_no, ayet_in_sure)}*")
        if sec["meal"]:
            st.markdown(f"**{sure_no}:{ayet_in_sure}** — {tr['text']}")
        else:
            st.caption(f"{sure_no}:{ayet_in_sure}")
        if sec["ses"] and audio_url:
            st.audio(audio_url)


def ayet_listesi(ayetler_ar, ayetler_tr, ayetler_ses, sayfa_boyutu=10, key="ay"):
    """Ayetleri sayfalayarak gösterir. Okunuş, meal ve ses açılıp kapatılabilir."""
    toplam = len(ayetler_ar)
    c1, c2, c3, c4 = st.columns(4)
    sec = {
        "okunus": c1.checkbox("Okunuş", value=True, key=f"{key}_o"),
        "meal": c2.checkbox("Meal", value=True, key=f"{key}_m"),
        "ses": c3.checkbox("Ses", value=True, key=f"{key}_s"),
    }
    akis = c4.checkbox("Akış modu", value=False, key=f"{key}_a", help="Ayetleri kartsız, kesintisiz okuma düzeninde gösterir")
    sayfa_sayisi = max(1, (toplam + sayfa_boyutu - 1) // sayfa_boyutu)
    sayfa = st.number_input("Sayfa", 1, sayfa_sayisi, 1, key=f"{key}_sayfa") if sayfa_sayisi > 1 else 1
    st.caption(f"{toplam} ayet · sayfa {sayfa}/{sayfa_sayisi}")
    if sec["okunus"]:
        st.caption(OKUNUS_NOT)
    bas = (sayfa - 1) * sayfa_boyutu
    if sec["ses"]:
        sesli = [(t_s.get("audio"), f"{a['surah']['englishName']} {a['numberInSurah']}") for a, t_s in zip(ayetler_ar, ayetler_ses) if t_s.get("audio")]
        if sesli:
            st.markdown("**Sırayla dinle** (bu sayfadan başlar, sonraki ayetlere kendiliğinden geçer)")
            oynatici([x[0] for x in sesli], [x[1] for x in sesli], min(bas, len(sesli) - 1))
    dilim = list(zip(ayetler_ar[bas:bas + sayfa_boyutu], ayetler_tr[bas:bas + sayfa_boyutu], ayetler_ses[bas:bas + sayfa_boyutu]))

    if akis:
        ar_parca, ok_parca = [], []
        for a, t, s in dilim:
            sn, an = a["surah"]["number"], a["numberInSurah"]
            if an == 1 and sn not in (1, 9):
                ar_parca.append(f"<b>{a['surah']['englishName']}</b> " + BESMELE)
                ok_parca.append(f"<b>{a['surah']['englishName']}</b> " + okunus(BESMELE))
            ar_parca.append(f"{strip_bismillah(a['text'], sn, an)} ﴿{an}﴾")
            ok_parca.append(f"{okunus_c(a['text'], sn, an)} <sup>({an})</sup>")
        arabic("<br>".join(ar_parca), 2.0)
        if sec["okunus"]:
            st.markdown("<div style='line-height:1.9;font-size:1.05rem'><i>" + " ".join(ok_parca) + "</i></div>", unsafe_allow_html=True)
        return

    for a, t, s in dilim:
        sure_no = a["surah"]["number"]
        ayet_no = a["numberInSurah"]
        if ayet_no == 1 and sure_no not in (1, 9):
            st.markdown(
                f"<div style='text-align:center;margin-top:8px'><b>{a['surah']['englishName']}</b> Sûresi</div>",
                unsafe_allow_html=True,
            )
            arabic(BESMELE, 1.8, center=True)
            if sec["okunus"]:
                st.markdown(f"<div style='text-align:center'><i>{okunus(BESMELE)}</i></div>", unsafe_allow_html=True)
        _ayet_karti(a, t, s.get("audio"), sure_no, ayet_no, sec)


# ======================================================================
# modules/elifba.py
# ======================================================================
def _harf_karti(h):
    harf, ad, ses, kalin, ipucu = h
    a, b, c, d = sekiller(harf)
    with st.container(border=True):
        st.markdown(f'<div class="ar" style="font-size:3.2rem;text-align:center">{harf}</div>', unsafe_allow_html=True)
        st.markdown(f"<div style='text-align:center'><b>{ad}</b> · <code>{ses}</code></div>", unsafe_allow_html=True)
        st.markdown(
            f'<div class="ar" style="font-size:1.6rem;text-align:center;direction:rtl">{d} &nbsp; {c} &nbsp; {b} &nbsp; {a}</div>',
            unsafe_allow_html=True,
        )
        st.caption("sonda · ortada · başta · ayrı")
        if ipucu:
            with st.expander("Okuyuş ipucu"):
                st.write(ipucu)


def _harfler():
    st.write("28 harfin adı, sesi ve yazılış şekillerine bakın. Bazı harfler (ا د ذ ر ز و) kendinden sonraki harfe bağlanmaz.")
    for i in range(0, len(HARFLER), 4):
        cols = st.columns(4)
        for col, h in zip(cols, HARFLER[i:i + 4]):
            with col:
                _harf_karti(h)


def _harekeler():
    st.write("Harekeler, harfin nasıl okunacağını gösteren işaretlerdir.")
    rows = []
    for isaret, ad, ok, ac in HAREKELER:
        rows.append(f"| ب{isaret} | {ad} | {ok} | {ac} |")
    st.markdown("| Örnek | Ad | Okunuş | Açıklama |\n|---|---|---|---|\n" + "\n".join(rows))
    st.divider()
    st.subheader("Harekeli okuma")
    secenek = [h for h in HARFLER if h[0] != "ا"]
    ad = st.selectbox("Harf seçin", [f"{h[0]}  {h[1]}" for h in secenek])
    h = secenek[[f"{x[0]}  {x[1]}" for x in secenek].index(ad)]
    harf, hadi, ses, kalin, _ = h
    sesliler = ("a", "ı", "u") if kalin else ("e", "i", "u")
    cols = st.columns(3)
    for col, (isaret, ad2), sesli in zip(cols, [("َ", "Üstün"), ("ِ", "Esre"), ("ُ", "Ötre")], sesliler):
        with col, st.container(border=True):
            st.markdown(f'<div class="ar" style="font-size:3rem;text-align:center">{harf}{isaret}</div>', unsafe_allow_html=True)
            st.markdown(f"<div style='text-align:center'>{ad2}: <b>{ses}{sesli}</b></div>", unsafe_allow_html=True)
    st.caption("Okunuşlar Türkçe harflerle yaklaşıktır; tam telaffuz için bir hocadan dinlemeniz önerilir.")


def _yeni_soru():
    ss = st.session_state
    ss.eq_harf = random.choice(HARFLER)
    ss.eq_sekil = random.randint(0, 3)
    dogru = ss.eq_harf[1]
    yanlis = random.sample([h[1] for h in HARFLER if h[1] != dogru], 3)
    secenek = yanlis + [dogru]
    random.shuffle(secenek)
    ss.eq_secenek = secenek
    ss.eq_kontrol = False
    ss.eq_n = ss.get("eq_n", 0) + 1


def _alistirma():
    ss = st.session_state
    ss.setdefault("eq_dogru", 0)
    ss.setdefault("eq_toplam", 0)
    if "eq_harf" not in ss:
        _yeni_soru()

    en_iyi = get_prog("elifba_en_iyi", 0)
    c1, c2, c3 = st.columns(3)
    c1.metric("Doğru", ss.eq_dogru)
    c2.metric("Toplam", ss.eq_toplam)
    c3.metric("En iyi seri skoru", en_iyi)

    harf = ss.eq_harf
    gosterim = sekiller(harf[0])[ss.eq_sekil]
    sekil_ad = ["Ayrı", "Başta", "Ortada", "Sonda"][ss.eq_sekil]
    st.markdown(f'<div class="ar" style="font-size:5rem;text-align:center">{gosterim}</div>', unsafe_allow_html=True)
    st.markdown(f"<div style='text-align:center'>Yazılış şekli: {sekil_ad}</div>", unsafe_allow_html=True)

    secim = st.radio("Bu harfin adı nedir?", ss.eq_secenek, index=None, key=f"eq_radio_{ss.eq_n}")
    if not ss.eq_kontrol:
        if st.button("Kontrol et", disabled=secim is None):
            ss.eq_kontrol = True
            ss.eq_toplam += 1
            if secim == harf[1]:
                ss.eq_dogru += 1
                ss.eq_sonuc = True
                if ss.eq_dogru > en_iyi:
                    set_prog("elifba_en_iyi", ss.eq_dogru)
            else:
                ss.eq_sonuc = False
            st.rerun()
    else:
        if ss.eq_sonuc:
            st.success("Doğru! 🎉")
        else:
            st.error(f"Yanlış. Doğru cevap: {harf[1]}")
        if st.button("Sonraki soru"):
            _yeni_soru()
            st.rerun()
    if st.button("Skoru sıfırla"):
        ss.eq_dogru = 0
        ss.eq_toplam = 0
        _yeni_soru()
        st.rerun()


# ---------- Elifba Yolu: Diyanet "Elif-Ba" kitabının sırasına göre ----------
# Sıra: harfler (benzer şekilli gruplar, ilk grupta harekeler de) -> med -> cezm -> şedde
# -> tenvin -> peygamber isimleri -> Lafzatullah (ince/kalın) -> okuma sayfaları -> sınav.
EY_KEY = "elifba_kitap"
EY_GRUPLAR = ["ابتث", "جحخ", "دذرز", "سشصض", "طظعغ", "فقكل", "منهوي"]
_HARF = {h[0]: h for h in HARFLER}
_EY_G = [[_HARF[c] for c in s] for s in EY_GRUPLAR]
EY_ASAMALAR = [{"id": i, "tip": "harf", "grup": i, "ad": f"Harfler {i + 1}"} for i in range(7)] + [
    {"id": 7, "tip": "med", "ad": "Med harfleri (ا و ي)"},
    {"id": 8, "tip": "cezm", "ad": "Cezm"},
    {"id": 9, "tip": "sedde", "ad": "Şedde"},
    {"id": 10, "tip": "tenvin", "ad": "Tenvin"},
    {"id": 11, "tip": "peygamber", "ad": "Peygamber isimleri"},
    {"id": 12, "tip": "lafz", "ad": "Lafzatullah (ince ve kalın)"},
    {"id": 13, "tip": "sure", "ad": "Okuma sayfaları (Fâtiha, Kevser, Asr, İhlâs)"},
    {"id": 14, "tip": "sinav", "ad": "Elifba sınavı"},
]
EY_ASAMALAR[0]["ad"] = "Harfler 1 ve harekeler"

# (Arapça, okunuş, anlam)
EY_KELIME = {
    "med": [("بَاب", "bâb", "kapı"), ("نُور", "nûr", "ışık"), ("كِتَاب", "kitâb", "kitap"), ("قَالَ", "kâle", "dedi"), ("دِين", "dîn", "din")],
    "cezm": [("شَمْس", "şems", "güneş"), ("يَوْم", "yevm", "gün"), ("بَحْر", "bahr", "deniz"), ("نَجْم", "necm", "yıldız"), ("عِلْم", "ilm", "ilim, bilgi"), ("قَلْب", "kalb", "kalp")],
    "sedde": [("رَبّ", "rabb", "rab, terbiye eden"), ("حَقّ", "hakk", "hak, gerçek"), ("أُمّ", "umm", "anne"), ("ثُمَّ", "summe", "sonra"), ("مُحَمَّد", "muhammed", "Hz. Muhammed"), ("ظَنَّ", "zanne", "sandı")],
    "tenvin": [
        ("كِتَابٌ", "kitâbun", "kitap"), ("قَلَمٌ", "kalemun", "kalem"), ("بَيْتٌ", "beytun", "ev"),
        ("نُورٌ", "nûrun", "ışık"), ("مَاءٌ", "mâ'un", "su"), ("سَلَامٌ", "selâmun", "selam, barış"),
        ("قُرْآنٌ", "kur'ânun", "okunan, Kur'an"), ("إِنْسَانٌ", "insânun", "insan"), ("مَسْجِدٌ", "mescidun", "mescit"),
    ],
    "peygamber": [
        ("آدَم", "Âdem", "ilk insan ve ilk peygamber"), ("نُوح", "Nûh", "tufan peygamberi"),
        ("إِبْرَاهِيم", "İbrâhîm", "Kâbe'yi inşa eden peygamber"), ("إِسْمَاعِيل", "İsmâ'îl", "İbrâhîm'in oğlu"),
        ("يُوسُف", "Yûsuf", "kıssası Kur'an'da anlatılan peygamber"), ("دَاوُود", "Dâvûd", "Zebur verilen peygamber"),
        ("سُلَيْمَان", "Süleymân", "Dâvûd'un oğlu, hükümdar peygamber"), ("مُوسَى", "Mûsâ", "Tevrat verilen peygamber"),
        ("عِيسَى", "Îsâ", "İncil verilen peygamber"), ("مُحَمَّد", "Muhammed", "son peygamber"),
    ],
}
_EY_TUM = [k for l in EY_KELIME.values() for k in l]

# (soru, Arapça, doğru, [yanlışlar], açıklama)
EY_CEZM_S = [
    ("Harfin üzerindeki bu işaret (ْ) ne yapar?", "بْ", "Harfi sessiz okutur", ["Harfi uzatır", "Harfi iki kez okutur", "“e” sesi verir"], "Cezm (sükûn) harfi sesli değil, sessiz okutur."),
    ("Bu nasıl okunur?", "أَبْ", "eb", ["be", "ebe", "bi"], "Hemze üstünle “e”, be cezmli olduğu için sadece “b”: eb."),
    ("Bu nasıl okunur?", "كُتْ", "kut", ["kit", "tuk", "kat"], "Kef ötreyle “ku”, te cezmli olduğu için “t”: kut."),
]
EY_SEDDE_S = [
    ("Harfin üzerindeki bu işaret (ّ) ne yapar?", "بَّ", "Harfi iki kez, vurgulu okutur", ["Harfi sessiz okutur", "Harfi uzatır", "Hiçbir şey yapmaz"], "Şedde harfi iki harf gibi okutur."),
    ("Bu nasıl okunur?", "بَّ", "bbe", ["be", "eb", "bi"], "Şeddeli be iki kez okunur: bbe."),
    ("Bu nasıl okunur?", "رَبَّ", "rabbe", ["rabe", "rebbe", "rabb"], "Ra üstünle “ra”, şeddeli be “bbe”: rabbe."),
]

# (Arapça, tür, anlam, neden)
EY_LAFZ = [
    ("قَالَ ٱللَّهُ", "Kalın", "Allah dedi", "Önündeki harf üstünlü"),
    ("وَٱللَّهُ", "Kalın", "Allah", "Önündeki vav üstünlü"),
    ("رَسُولُ ٱللَّهِ", "Kalın", "Allah'ın elçisi", "Önündeki lam ötreli"),
    ("بِسْمِ ٱللَّهِ", "İnce", "Allah'ın adıyla", "Önündeki mim esreli"),
    ("لِلَّهِ", "İnce", "Allah'a aittir", "Önündeki lam esreli"),
    ("فِي ٱللَّهِ", "İnce", "Allah için, Allah uğrunda", "Önündeki ye esreli"),
]

# Okuma sayfaları: (sûre, [ayetler])
EY_SURELER = [
    ("Fâtiha", ["بِسْمِ ٱللَّهِ ٱلرَّحْمَٰنِ ٱلرَّحِيمِ", "ٱلْحَمْدُ لِلَّهِ رَبِّ ٱلْعَٰلَمِينَ", "ٱلرَّحْمَٰنِ ٱلرَّحِيمِ", "مَٰلِكِ يَوْمِ ٱلدِّينِ", "إِيَّاكَ نَعْبُدُ وَإِيَّاكَ نَسْتَعِينُ", "ٱهْدِنَا ٱلصِّرَٰطَ ٱلْمُسْتَقِيمَ", "صِرَٰطَ ٱلَّذِينَ أَنْعَمْتَ عَلَيْهِمْ غَيْرِ ٱلْمَغْضُوبِ عَلَيْهِمْ وَلَا ٱلضَّآلِّينَ"]),
    ("Kevser", ["إِنَّآ أَعْطَيْنَٰكَ ٱلْكَوْثَرَ", "فَصَلِّ لِرَبِّكَ وَٱنْحَرْ", "إِنَّ شَانِئَكَ هُوَ ٱلْأَبْتَرُ"]),
    ("Asr", ["وَٱلْعَصْرِ", "إِنَّ ٱلْإِنسَٰنَ لَفِى خُسْرٍ", "إِلَّا ٱلَّذِينَ ءَامَنُوا۟ وَعَمِلُوا۟ ٱلصَّٰلِحَٰتِ وَتَوَاصَوْا۟ بِٱلْحَقِّ وَتَوَاصَوْا۟ بِٱلصَّبْرِ"]),
    ("İhlâs", ["قُلْ هُوَ ٱللَّهُ أَحَدٌ", "ٱللَّهُ ٱلصَّمَدُ", "لَمْ يَلِدْ وَلَمْ يُولَدْ", "وَلَمْ يَكُن لَّهُۥ كُفُوًا أَحَدٌۢ"]),
]
_EY_AYETLER = [(ad, ar) for ad, l in EY_SURELER for ar in l]

_EY_HR = [("َ", "üstün", 0), ("ِ", "esre", 1), ("ُ", "ötre", 2)]
_EY_TN = [("ً", "en"), ("ٍ", "in"), ("ٌ", "un")]
_EY_MD = [("ا", "َ", "â", "e"), ("ي", "ِ", "î", "i"), ("و", "ُ", "û", "u")]
_EY_FORM = ["ayrı", "başta", "ortada", "sonda"]
_EY_INCE = [h for h in HARFLER if h[0] in "بتكلمن"]
_EY_INCE_MED = [h for h in HARFLER if h[0] in "بتسمنل"]


def _ey_soru(soru, dogru, yanlislar, ar, aciklama, rnd):
    yanlis = []
    for y in yanlislar:
        if y != dogru and y not in yanlis:
            yanlis.append(y)
    secenek = [dogru] + yanlis[:3]
    rnd.shuffle(secenek)
    return {"soru": soru, "ar": ar, "secenek": secenek, "dogru": dogru, "aciklama": aciklama}


def _ey_ad(h, havuz, rnd):
    f = rnd.randrange(4)
    diger = [x[1] for x in havuz if x[1] != h[1]]
    rnd.shuffle(diger)
    return _ey_soru(f"Bu harfin adı nedir? (yazılış: {_EY_FORM[f]})", h[1], diger, sekiller(h[0])[f], f"{h[0]} harfinin adı {h[1]}, sesi “{h[2]}”.", rnd)


def _ey_harf(h, havuz, rnd):
    diger = [x[0] for x in havuz if x[0] != h[0]]
    rnd.shuffle(diger)
    return _ey_soru(f"Hangisi {h[1]} harfidir?", h[0], diger, "", f"{h[1]} harfi: {h[0]}", rnd)


def _ey_hareke(rnd, i, havuz=None):
    havuz = havuz or [h for h in HARFLER if h[0] not in "اع"]
    h = rnd.choice(havuz)
    isaret, ad, idx = _EY_HR[i % 3]

    def oku(x):
        return x[2] + (("a", "ı", "u") if x[3] else ("e", "i", "u"))[idx]

    sesli = ("a", "ı", "u") if h[3] else ("e", "i", "u")
    yanlis = [h[2] + sesli[j] for j in range(3) if j != idx]
    yanlis.append(rnd.choice([oku(x) for x in havuz if oku(x) != oku(h) and oku(x) not in yanlis]))
    return _ey_soru("Bu nasıl okunur?", oku(h), yanlis, h[0] + isaret, f"{h[1]} harfi {ad} ile “{oku(h)}” okunur.", rnd)


def _ey_isaret(rnd):
    isaret, ad, _ = rnd.choice(_EY_HR)
    return _ey_soru("Harfteki bu işaretin adı nedir?", ad.capitalize(), [x[1].capitalize() for x in _EY_HR], rnd.choice("بتج") + isaret, f"Bu işaret {ad} işaretidir.", rnd)


def _ey_tenvin(rnd, i):
    h = rnd.choice(_EY_INCE)
    isaret, son = _EY_TN[i % 3]
    yanlis = [h[2] + x[1] for j, x in enumerate(_EY_TN) if j != i % 3] + [h[2] + "e"]
    return _ey_soru("Bu nasıl okunur?", h[2] + son, yanlis, h[0] + isaret, f"Tenvin kelime sonunda “{son}” sesi verir: {h[2]}{son}.", rnd)


def _ey_med(rnd, i):
    h = rnd.choice(_EY_INCE_MED)
    m = _EY_MD[i % 3]
    yanlis = [h[2] + x[2] for x in _EY_MD if x is not m] + [h[2] + m[3]]
    return _ey_soru("Bu nasıl okunur?", h[2] + m[2], yanlis, h[0] + m[1] + m[0], f"Uzatma harfi sesi uzatır: {h[2]}{m[2]}.", rnd)


def _ey_kelime(rnd, k, liste, soru="Bu kelime nasıl okunur?"):
    ayni = [x[1] for x in liste if x != k]
    baska = [x[1] for x in _EY_TUM if x not in liste]
    rnd.shuffle(ayni)
    rnd.shuffle(baska)
    return _ey_soru(soru, k[1], ayni + baska, k[0], f"{k[0]} = {k[1]} ({k[2]})", rnd)


def _ey_lafz(rnd, k):
    ar, tur, _, neden = k
    kucuk = "kalın" if tur == "Kalın" else "ince"
    yanlis = ["İnce" if tur == "Kalın" else "Kalın", "Hiç okunmaz", "Uzatılarak okunur"]
    return _ey_soru("Bu ifadedeki Allah lafzının lamı nasıl okunur?", tur, yanlis, ar, f"{neden}, bu yüzden lam {kucuk} okunur.", rnd)


def _ey_ayet(rnd, v):
    ad, ar = v
    ok = okunus_c(ar, 0, 0)
    diger = [okunus_c(x[1], 0, 0) for x in _EY_AYETLER if x[1] != ar]
    rnd.shuffle(diger)
    return _ey_soru("Bu ayet nasıl okunur?", ok, diger, ar, f"{ad} Sûresi: {ok}", rnd)


def _ey_statik(rnd, q):
    return _ey_soru(q[0], q[2], q[3], q[1], q[4], rnd)


def _ey_sorular(a, rnd):
    t = a["tip"]
    if t == "harf":
        s = a["grup"]
        G = _EY_G[s]
        E = [h for g in _EY_G[:s] for h in g]
        havuz = G + E
        qs = [_ey_ad(h, havuz, rnd) for h in G]
        qs.append(_ey_ad(rnd.choice(E or G), havuz, rnd))
        qs.append(_ey_harf(rnd.choice(G), havuz, rnd))
        hp = [h for h in havuz if h[0] not in "اع"]
        qs += [_ey_hareke(rnd, rnd.randrange(3), hp) for _ in range(2)]
        if s == 0:
            qs.append(_ey_isaret(rnd))
    elif t == "med":
        qs = [_ey_med(rnd, i) for i in range(3)]
        qs += [_ey_kelime(rnd, k, EY_KELIME["med"]) for k in rnd.sample(EY_KELIME["med"], 3)]
    elif t in ("cezm", "sedde"):
        qs = [_ey_statik(rnd, q) for q in (EY_CEZM_S if t == "cezm" else EY_SEDDE_S)]
        qs += [_ey_kelime(rnd, k, EY_KELIME[t]) for k in rnd.sample(EY_KELIME[t], 3)]
    elif t == "tenvin":
        qs = [_ey_tenvin(rnd, i) for i in range(3)]
        qs += [_ey_kelime(rnd, k, EY_KELIME["tenvin"]) for k in rnd.sample(EY_KELIME["tenvin"], 3)]
    elif t == "peygamber":
        qs = [_ey_kelime(rnd, k, EY_KELIME["peygamber"], "Bu peygamber ismi nasıl okunur?") for k in rnd.sample(EY_KELIME["peygamber"], 6)]
    elif t == "lafz":
        qs = [_ey_lafz(rnd, k) for k in EY_LAFZ]
    elif t == "sure":
        qs = [_ey_ayet(rnd, v) for v in rnd.sample(_EY_AYETLER, 6)]
    else:
        qs = [_ey_ad(rnd.choice(HARFLER), HARFLER, rnd) for _ in range(2)]
        qs.append(_ey_hareke(rnd, rnd.randrange(3)))
        qs.append(_ey_med(rnd, rnd.randrange(3)))
        qs.append(_ey_statik(rnd, rnd.choice(EY_CEZM_S)))
        qs.append(_ey_statik(rnd, rnd.choice(EY_SEDDE_S)))
        qs.append(_ey_tenvin(rnd, rnd.randrange(3)))
        qs.append(_ey_kelime(rnd, rnd.choice(EY_KELIME["peygamber"]), EY_KELIME["peygamber"], "Bu peygamber ismi nasıl okunur?"))
        qs.append(_ey_lafz(rnd, rnd.choice(EY_LAFZ)))
        qs.append(_ey_ayet(rnd, rnd.choice(_EY_AYETLER)))
    rnd.shuffle(qs)
    return qs


def _ey_hece_satirlari(G):
    satirlar = []
    for h in G:
        harf, ad, ses, kalin = h[0], h[1], h[2], h[3]
        if harf == "ا":
            ar, ok = ["أَ", "إِ", "أُ"], ["e", "i", "u"]
        else:
            sesli = ("a", "ı", "u") if kalin else ("e", "i", "u")
            ar = [harf + m[0] for m in _EY_HR]
            ok = [ses + x for x in sesli]
        satirlar.append(f'<div class="eyh"><span class="ar eyh-a">{"&nbsp; ".join(ar)}</span><span><b>{ad}</b> · {" · ".join(ok)}</span></div>')
    st.markdown("".join(satirlar), unsafe_allow_html=True)


def _ey_kelime_listesi(liste, boyut=2.0):
    for ar, ok, an in liste:
        c1, c2 = st.columns([2, 3])
        with c1:
            arabic(ar, boyut, center=True)
        with c2:
            st.markdown(f"**{ok}** ({an})")


def _ey_ogren(a):
    t = a["tip"]
    if t == "harf":
        s = a["grup"]
        G = _EY_G[s]
        if s == 0:
            st.write("Kitaptaki gibi ilk grupta harflerle birlikte üç kısa harekeyi de öğreniyoruz. Hareke, harfin hangi sesle okunacağını gösterir.")
            for isaret, ad, ok, ac in HAREKELER[:3]:
                c1, c2 = st.columns([1, 4])
                with c1:
                    arabic("ب" + isaret, 2.4, center=True)
                with c2:
                    st.markdown(f"**{ad}** · okunuş: **{ok}**. {ac}")
            st.markdown("---")
        st.write("Harfler, kitaptaki gibi birbirine benzeyen şekillere göre gruplandı. Her kartta harfin adını, sesini ve ayrı, başta, ortada, sonda yazılışını gör. Harf kelimede bulunduğu yere göre şekil değiştirir.")
        n = 4 if len(G) == 4 else 3
        for i in range(0, len(G), n):
            cols = st.columns(n)
            for col, h in zip(cols, G[i:i + n]):
                with col:
                    _harf_karti(h)
        st.markdown("**Hece okuma:** her harfi üstün, esre ve ötre ile oku.")
        _ey_hece_satirlari(G)
        if any(h[3] for h in G):
            st.info("Kalın harflerde (خ ص ض ط ظ غ ق) üstün “a”, esre “ı” okunur: ص → sa, sı, su.")
        if any(h[0] in BAGLANMAZ for h in G):
            st.caption("ا د ذ ر ز و harfleri kendinden sonraki harfe bağlanmaz.")
    elif t == "med":
        st.write("Elif, ye ve vav harfleri uygun hareke sonrası geldiğinde sesi uzatır: üstünden sonra elif (â), esreden sonra ye (î), ötreden sonra vav (û).")
        for harf, isaret, uzun, _ in _EY_MD:
            c1, c2 = st.columns([1, 4])
            with c1:
                arabic("ب" + isaret + harf, 2.4, center=True)
            with c2:
                st.markdown(f"**b{uzun}**")
        st.markdown("**Kelime okuma**")
        _ey_kelime_listesi(EY_KELIME["med"])
    elif t == "cezm":
        st.write("**Cezm** (ْ) harfin üstüne konur ve harfi sessiz okutur: ünlü sesi vermez, önceki harfe bağlanır.")
        for ar, ok, ac in [("أَبْ", "eb", "be cezmli, sadece “b”"), ("كُتْ", "kut", "te cezmli, sadece “t”")]:
            c1, c2 = st.columns([1, 4])
            with c1:
                arabic(ar, 2.2, center=True)
            with c2:
                st.markdown(f"**{ok}** ({ac})")
        st.markdown("**Kelime okuma**")
        _ey_kelime_listesi(EY_KELIME["cezm"])
    elif t == "sedde":
        st.write("**Şedde** (ّ) harfin üstüne konur ve harfi iki kez, vurgulu okutur. İlk harf önceki sese bağlanır, ikincisi hareke ile okunur.")
        for ar, ok, ac in [("بَّ", "bbe", "şeddeli harf iki kez"), ("رَبَّ", "rabbe", "ra + şeddeli be")]:
            c1, c2 = st.columns([1, 4])
            with c1:
                arabic(ar, 2.2, center=True)
            with c2:
                st.markdown(f"**{ok}** ({ac})")
        st.markdown("**Kelime okuma**")
        _ey_kelime_listesi(EY_KELIME["sedde"])
    elif t == "tenvin":
        st.write("**Tenvin**, kelimenin sonunda çift hareke olarak görünür ve sonuna “n” sesi ekler.")
        for isaret, son in _EY_TN:
            c1, c2 = st.columns([1, 4])
            with c1:
                arabic("ب" + isaret, 2.4, center=True)
            with c2:
                st.markdown(f"**b{son}**")
        st.markdown("**Kelime okuma**")
        _ey_kelime_listesi(EY_KELIME["tenvin"])
    elif t == "peygamber":
        st.write("Öğrendiklerini peygamber isimlerini okuyarak pekiştir.")
        _ey_kelime_listesi(EY_KELIME["peygamber"])
    elif t == "lafz":
        st.write("**Lafzatullah**, Allah lafzıdır. Lafzdaki lam, önündeki harfin harekesine göre okunur: önünde **üstün veya ötre** varsa **kalın**, **esre** varsa **ince** okunur.")
        for ar, tur, an, neden in EY_LAFZ:
            c1, c2, c3 = st.columns([3, 1, 3])
            with c1:
                arabic(ar, 1.8, center=True)
            with c2:
                st.markdown(f"**{tur}**")
            with c3:
                st.caption(f"{an}. {neden}.")
    elif t == "sure":
        st.write("Öğrendiklerinle kısa sûreleri oku. Okunuşlar yaklaşık gösterimdir. Doğru telaffuzu Kur'an Cüzler bölümünde imamların sesinden dinleyebilirsin.")
        for i, (ad, ayetler) in enumerate(EY_SURELER):
            with st.expander(f"{ad} Sûresi ({len(ayetler)} ayet)", expanded=i == 0):
                for n, ar in enumerate(ayetler, 1):
                    arabic(ar, 1.9)
                    st.markdown(f"*{n}.* {okunus_c(ar, 0, 0)}")
    else:
        st.write("Son aşama! Harfler, harekeler, cezm, şedde, tenvin, peygamber isimleri, Lafzatullah ve sûre ayetlerinden karışık 10 soru gelecek. En az 9'unu bilmen gerekiyor.")


def _ey_tamamla(asama_id):
    ss = st.session_state
    d = get_prog(EY_KEY, {"tamam": []})
    t = set(d.get("tamam", []))
    t.add(asama_id)
    d["tamam"] = sorted(t)
    set_prog(EY_KEY, d)
    ss["ey_sec"] = min(asama_id + 1, len(EY_ASAMALAR) - 1)
    ss["ey_quiz"] = None


def _ey_yeniden():
    st.session_state["ey_quiz"] = None


def _ey_sifirla():
    set_prog(EY_KEY, {"tamam": []})
    st.session_state["ey_sec"] = 0
    st.session_state["ey_quiz"] = None


def _ey_quiz(a, tamam):
    ss = st.session_state
    q = ss.get("ey_quiz")
    if not q or q["asama"] != a["id"]:
        ss["ey_n"] = ss.get("ey_n", 0) + 1
        q = {"asama": a["id"], "qs": _ey_sorular(a, random.Random()), "i": 0, "dogru": 0, "kontrol": False, "sonuc": None, "n": ss["ey_n"]}
        ss["ey_quiz"] = q
    toplam = len(q["qs"])
    gecme = toplam - 1
    if q["i"] >= toplam:
        if q["dogru"] >= gecme:
            st.success(f"Tebrikler! {toplam} sorudan {q['dogru']} tanesini bildin.")
            if a["id"] not in tamam:
                st.button("Aşamayı tamamla ve devam et ▶", type="primary", on_click=_ey_tamamla, args=(a["id"],), key=f"ey_ok_{q['n']}")
            elif a["id"] < len(EY_ASAMALAR) - 1:
                st.button("Sonraki aşamaya geç ▶", on_click=lambda i=a["id"]: ss.update(ey_sec=i + 1, ey_quiz=None), key=f"ey_nx_{q['n']}")
        else:
            st.warning(f"{toplam} sorudan {q['dogru']} tanesini bildin. Geçmek için en az {gecme} doğru gerekiyor. Konuyu tekrar okuyup yeniden dene.")
            st.button("Tekrar dene", on_click=_ey_yeniden, key=f"ey_tr_{q['n']}")
        return
    st.progress(q["i"] / toplam, text=f"Soru {q['i'] + 1}/{toplam} · geçmek için {gecme} doğru")
    s = q["qs"][q["i"]]
    st.markdown(f"**{s['soru']}**")
    if s["ar"]:
        arabic(s["ar"], 3.2, center=True)
    secim = st.radio("Cevap", s["secenek"], index=None, key=f"eyr_{q['n']}_{q['i']}", label_visibility="collapsed")
    if not q["kontrol"]:
        if st.button("Kontrol et", disabled=secim is None, key=f"eyk_{q['n']}_{q['i']}"):
            q["kontrol"] = True
            q["sonuc"] = secim == s["dogru"]
            q["dogru"] += int(q["sonuc"])
            st.rerun()
    else:
        if q["sonuc"]:
            st.success(f"Doğru! {s['aciklama']}")
        else:
            st.error(f"Yanlış. Doğru cevap: {s['dogru']}. {s['aciklama']}")
        if st.button("Sonraki ▶", key=f"eys_{q['n']}_{q['i']}"):
            q["i"] += 1
            q["kontrol"] = False
            st.rerun()


def _ey_serit(tamam, sec):
    dugumler = []
    for a in EY_ASAMALAR:
        i = a["id"]
        acik = i == 0 or (i - 1) in tamam
        sinif = "done" if i in tamam else ("open" if acik else "lock")
        if i == sec:
            sinif += " sel"
        ic = "✓" if i in tamam else (str(i + 1) if acik else "🔒")
        dugumler.append(f'<div class="eyn {sinif}" title="{a["ad"]}">{ic}</div>')
    st.markdown('<div class="eys">' + "".join(dugumler) + "</div>", unsafe_allow_html=True)


def _elifba_yolu():
    ss = st.session_state
    tamam = set(get_prog(EY_KEY, {"tamam": []}).get("tamam", []))
    ilk = next((a["id"] for a in EY_ASAMALAR if a["id"] not in tamam), EY_ASAMALAR[-1]["id"])
    ss.setdefault("ey_sec", ilk)
    acik = [a for a in EY_ASAMALAR if a["id"] == 0 or (a["id"] - 1) in tamam]
    ids = [a["id"] for a in acik]
    if ss["ey_sec"] not in ids:
        ss["ey_sec"] = ilk

    st.progress(len(tamam) / len(EY_ASAMALAR), text=f"{len(tamam)}/{len(EY_ASAMALAR)} aşama tamamlandı")
    _ey_serit(tamam, ss["ey_sec"])

    def etiket(a):
        on = " ".join(h[0] for h in _EY_G[a["grup"]]) if a["tip"] == "harf" else ""
        return f"{'✓' if a['id'] in tamam else '▶'} {a['id'] + 1}. {a['ad']}" + (f"  ({on})" if on else "")

    etiketler = [etiket(a) for a in acik]
    secim = st.selectbox("Aşama", etiketler, index=ids.index(ss["ey_sec"]), key=f"ey_box_{ss['ey_sec']}")
    yeni = ids[etiketler.index(secim)]
    if yeni != ss["ey_sec"]:
        ss["ey_sec"] = yeni
        ss["ey_quiz"] = None
        st.rerun()

    a = EY_ASAMALAR[ss["ey_sec"]]
    st.subheader(f"{a['id'] + 1}. aşama: {a['ad']}")
    with st.container(border=True):
        _ey_ogren(a)
    st.markdown("#### Alıştırma")
    _ey_quiz(a, tamam)

    if len(tamam) == len(EY_ASAMALAR):
        st.balloons()
        st.success("Elifba'yı bitirdin, Allah kabul etsin! Şimdi Kur'an Cüzler bölümünde ayetleri okuyabilirsin.")
        st.button("Kur'an Cüzler'e geç ▶", type="primary", on_click=_git, args=("cuzler",), key="ey_cuz")
    if tamam:
        with st.expander("İlerlemeyi sıfırla"):
            st.button("Elifba yolunu baştan başlat", on_click=_ey_sifirla, key="ey_sifirla")


def render_elifba():
    st.title("🔤 Elifba")
    t0, t1, t2, t3 = st.tabs(["🛤️ Elifba Yolu", "Harfler", "Harekeler", "Serbest alıştırma"])
    with t0:
        _elifba_yolu()
    with t1:
        _harfler()
    with t2:
        _harekeler()
    with t3:
        _alistirma()


# ======================================================================
# modules/cuzler.py
# ======================================================================
def render_cuzler():
    st.title("📖 Kur'an Cüzler")
    okunan = set(get_prog("hatim", []))

    st.write("30 cüzü okuyabilir; her ayetin Türkçe okunuşunu, Diyanet mealini görebilir ve Mescid-i Haram imamlarından birinin sesiyle dinleyebilirsiniz.")
    secenekler = [f"{n}. Cüz — {ad} {ay}" for n, ad, _, ay in CUZLER]
    secim = st.selectbox("Cüz seçin", secenekler, index=0)
    no = secenekler.index(secim) + 1
    _, ad, sure_no, ayet_no = CUZLER[no - 1]

    c1, c2 = st.columns([3, 1])
    c1.info(f"{no}. cüz **{ad} Sûresi, {ayet_no}. ayet** ile başlar.")
    isaretli = c2.checkbox("Okudum", value=no in okunan, key=f"cuz_okudum_{no}")
    if isaretli and no not in okunan:
        okunan.add(no)
        set_prog("hatim", sorted(okunan))
    elif not isaretli and no in okunan:
        okunan.discard(no)
        set_prog("hatim", sorted(okunan))

    kari = kari_sec()
    try:
        with st.spinner("Cüz yükleniyor..."):
            veri = ayet_yukle(f"/juz/{no}", kari)
        ar, tr, ses = (v["ayahs"] for v in veri)
    except Exception:
        st.error("Cüz yüklenemedi. İnternet bağlantınızı kontrol edip sayfayı yenileyin.")
        return

    ayet_listesi(ar, tr, ses, sayfa_boyutu=10, key=f"cuz{no}")


# ======================================================================
# modules/namaz.py
# ======================================================================
ILLER = [
    "Adana", "Adıyaman", "Afyonkarahisar", "Ağrı", "Aksaray", "Amasya", "Ankara", "Antalya", "Ardahan", "Artvin",
    "Aydın", "Balıkesir", "Bartın", "Batman", "Bayburt", "Bilecik", "Bingöl", "Bitlis", "Bolu", "Burdur", "Bursa",
    "Çanakkale", "Çankırı", "Çorum", "Denizli", "Diyarbakır", "Düzce", "Edirne", "Elazığ", "Erzincan", "Erzurum",
    "Eskişehir", "Gaziantep", "Giresun", "Gümüşhane", "Hakkâri", "Hatay", "Iğdır", "Isparta", "İstanbul", "İzmir",
    "Kahramanmaraş", "Karabük", "Karaman", "Kars", "Kastamonu", "Kayseri", "Kilis", "Kırıkkale", "Kırklareli",
    "Kırşehir", "Kocaeli", "Konya", "Kütahya", "Malatya", "Manisa", "Mardin", "Mersin", "Muğla", "Muş", "Nevşehir",
    "Niğde", "Ordu", "Osmaniye", "Rize", "Sakarya", "Samsun", "Şanlıurfa", "Siirt", "Sinop", "Sivas", "Şırnak",
    "Tekirdağ", "Tokat", "Trabzon", "Tunceli", "Uşak", "Van", "Yalova", "Yozgat", "Zonguldak",
]

VAKITLER = [("Fajr", "İmsak"), ("Sunrise", "Güneş"), ("Dhuhr", "Öğle"), ("Asr", "İkindi"), ("Maghrib", "Akşam"), ("Isha", "Yatsı")]

# aladhan API için şehir adlarının Latin harfli karşılığı
_TR = str.maketrans("ÇĞİÖŞÜçğıöşüÂâÎîÛû", "CGIOSUcgiosuAaIiUu")


def _latin(s: str) -> str:
    return s.translate(_TR)


def _vakitler(sehir: str, ulke: str):
    return get_json(
        "https://api.aladhan.com/v1/timingsByCity",
        (("city", _latin(sehir)), ("country", ulke), ("method", "13")),
    )["data"]


def render_namaz():
    st.title("🕌 Namaz Vakitleri")
    st.caption("Vakitler Aladhan servisinden, Diyanet hesaplama yöntemiyle alınır. Resmî vakitler için Diyanet'i esas alın.")

    c1, c2 = st.columns([1, 2])
    mod = c1.radio("Konum", ["Türkiye", "Diğer"], horizontal=True)
    if mod == "Türkiye":
        sehir = c2.selectbox("İl", ILLER, index=ILLER.index(get_prog("sehir", "İstanbul")))
        ulke = "Turkey"
    else:
        sehir = c2.text_input("Şehir (Latin harflerle)", "Mecca")
        ulke = st.text_input("Ülke (İngilizce)", "Saudi Arabia")
    if mod == "Türkiye" and sehir != get_prog("sehir"):
        set_prog("sehir", sehir)

    try:
        veri = _vakitler(sehir, ulke)
    except Exception:
        st.error("Vakitler alınamadı. Şehir adını kontrol edin veya internet bağlantınızı yenileyin.")
        return

    t = veri["timings"]
    tz = ZoneInfo(veri["meta"]["timezone"])
    simdi = datetime.now(tz)
    miladi = veri["date"]["gregorian"]["date"]
    hicri = veri["date"]["hijri"]
    st.subheader(f"{sehir} · {miladi}")
    st.caption(f"Hicrî: {hicri['day']} {hicri['month']['en']} {hicri['year']}")

    zamanlar = []
    for anahtar, ad in VAKITLER:
        s, d = (int(x) for x in t[anahtar].split(" ")[0].split(":"))
        zamanlar.append((ad, simdi.replace(hour=s, minute=d, second=0, microsecond=0)))

    siradaki = next(((ad, z) for ad, z in zamanlar if z > simdi), None)
    if siradaki is None:
        siradaki = (zamanlar[0][0], zamanlar[0][1] + timedelta(days=1))
    kalan = siradaki[1] - simdi
    saat, dk = divmod(int(kalan.total_seconds()) // 60, 60)
    st.success(f"Sıradaki vakit: **{siradaki[0]}** ({siradaki[1].strftime('%H:%M')}) · {saat} saat {dk} dakika kaldı")

    cols = st.columns(6)
    for col, (ad, z) in zip(cols, zamanlar):
        with col, st.container(border=True):
            st.markdown(f"<div style='text-align:center'>{ad}<br><b style='font-size:1.4rem'>{z.strftime('%H:%M')}</b></div>", unsafe_allow_html=True)


# ======================================================================
# modules/esma.py
# ======================================================================
def render_esma():
    st.title("✨ Esmâ-ül Hüsnâ")
    st.write("Allah'ın 99 güzel ismini öğrenin, ezberleyin ve kendinizi test edin.")
    ezber = set(get_prog("esma_ezber", []))
    st.progress(len(ezber) / len(ESMA), text=f"Ezberlenen: {len(ezber)}/{len(ESMA)}")

    t1, t2, t3 = st.tabs(["Tümü", "Kartlarla çalış", "Test"])

    with t1:
        ara = st.text_input("Ara (okunuş veya anlam)")
        for i, (ar, ok, an) in enumerate(ESMA, 1):
            if ara and ara.lower() not in (ok + an).lower():
                continue
            with st.container(border=True):
                a, b = st.columns([1, 3])
                with a:
                    arabic(ar, 2.0, center=True)
                with b:
                    st.markdown(f"**{i}. {ok}**")
                    st.write(an)
                if st.checkbox("Ezberledim", value=i in ezber, key=f"esma_e_{i}"):
                    ezber.add(i)
                else:
                    ezber.discard(i)
        if ezber != set(get_prog("esma_ezber", [])):
            set_prog("esma_ezber", sorted(ezber))

    with t2:
        ss = st.session_state
        ss.setdefault("esma_kart", 0)
        ss.setdefault("esma_acik", False)
        ar, ok, an = ESMA[ss.esma_kart]
        with st.container(border=True):
            st.markdown(f"<div style='text-align:center'>{ss.esma_kart + 1} / {len(ESMA)}</div>", unsafe_allow_html=True)
            arabic(ar, 4.0, center=True)
            if ss.esma_acik:
                st.markdown(f"<h3 style='text-align:center'>{ok}</h3>", unsafe_allow_html=True)
                st.markdown(f"<div style='text-align:center'>{an}</div>", unsafe_allow_html=True)
        c1, c2, c3 = st.columns(3)
        if c1.button("◀ Önceki", use_container_width=True):
            ss.esma_kart = (ss.esma_kart - 1) % len(ESMA)
            ss.esma_acik = False
            st.rerun()
        if c2.button("Cevabı göster", use_container_width=True):
            ss.esma_acik = not ss.esma_acik
            st.rerun()
        if c3.button("Sonraki ▶", use_container_width=True):
            ss.esma_kart = (ss.esma_kart + 1) % len(ESMA)
            ss.esma_acik = False
            st.rerun()

    with t3:
        ss = st.session_state
        if "esma_q" not in ss:
            ss.esma_q = random.randrange(len(ESMA))
            ss.esma_n = 0
            ss.esma_kontrol = False
            ss.esma_dogru = 0
            ss.esma_toplam = 0
        dogru = ESMA[ss.esma_q]
        rnd = random.Random(ss.esma_q * 1000 + ss.esma_n)
        yanlis = rnd.sample([e for e in ESMA if e is not dogru], 3)
        secenek = [e[1] for e in yanlis] + [dogru[1]]
        rnd.shuffle(secenek)
        st.metric("Skor", f"{ss.esma_dogru}/{ss.esma_toplam}")
        arabic(dogru[0], 3.5, center=True)
        secim = st.radio("Okunuşu hangisi?", secenek, index=None, key=f"esma_r_{ss.esma_q}_{ss.esma_n}")
        if not ss.esma_kontrol:
            if st.button("Kontrol et", disabled=secim is None, key="esma_kontrol_btn"):
                ss.esma_kontrol = True
                ss.esma_toplam += 1
                ss.esma_sonuc = secim == dogru[1]
                ss.esma_dogru += int(ss.esma_sonuc)
                st.rerun()
        else:
            if ss.esma_sonuc:
                st.success(f"Doğru! {dogru[1]}: {dogru[2]}")
            else:
                st.error(f"Yanlış. Doğrusu {dogru[1]}: {dogru[2]}")
            if st.button("Sonraki soru", key="esma_sonraki"):
                ss.esma_q = random.randrange(len(ESMA))
                ss.esma_n += 1
                ss.esma_kontrol = False
                st.rerun()


# ======================================================================
# modules/zikir.py
# ======================================================================
def _sayaclar() -> dict:
    return get_prog("zikir", {})


def render_zikir():
    st.title("📿 Günlük Zikir")
    st.caption("Sayaç her gün sıfırdan başlar. Dünkü sayılarınız geçmişte saklanır.")

    gun = today()
    veri = _sayaclar()
    bugun = veri.get(gun, {})

    adlar = [z[0] for z in ZIKIRLER]
    secim = st.selectbox("Zikir seçin", adlar)
    ad, ar, ok, an, hedef = ZIKIRLER[adlar.index(secim)]

    with st.container(border=True):
        arabic(ar, 2.6, center=True)
        st.markdown(f"<div style='text-align:center'><i>{ok}</i><br>{an}</div>", unsafe_allow_html=True)

    hedef = st.number_input("Hedef", 1, 10000, hedef, step=1, key=f"hedef_{ad}")
    sayi = bugun.get(ad, 0)
    st.markdown(
        f"<div style='text-align:center;font-size:4.5rem;font-weight:800'>{sayi}</div>"
        f"<div style='text-align:center;color:gray'>hedef {hedef}</div>",
        unsafe_allow_html=True,
    )
    st.progress(min(sayi / hedef, 1.0))
    if sayi >= hedef:
        st.success("Hedefe ulaştınız, Allah kabul etsin! 🤲")

    c1, c2, c3 = st.columns([3, 1, 1])
    if c1.button("＋ 1", use_container_width=True, type="primary"):
        bugun[ad] = sayi + 1
        veri[gun] = bugun
        set_prog("zikir", veri)
        st.rerun()
    if c2.button("−1", use_container_width=True) and sayi > 0:
        bugun[ad] = sayi - 1
        veri[gun] = bugun
        set_prog("zikir", veri)
        st.rerun()
    if c3.button("Sıfırla", use_container_width=True):
        bugun[ad] = 0
        veri[gun] = bugun
        set_prog("zikir", veri)
        st.rerun()

    st.divider()
    st.subheader("Bugünün özeti")
    if bugun:
        st.table({"Zikir": list(bugun.keys()), "Sayı": list(bugun.values())})
    else:
        st.write("Bugün henüz zikir yapılmadı.")
    st.info(TESBIHAT)


# ======================================================================
# modules/umre.py
# ======================================================================
def render_umre():
    st.title("🕋 Umre Rehberi")
    st.caption("Genel bilgilendirme amaçlıdır. Fıkhî ayrıntılar için Diyanet'e ve kafile rehberinize danışın.")
    t1, t2, t3, t4, t5 = st.tabs(["Adım adım", "Niyet ve Telbiye", "Tavaf Duaları", "Sa'y Duaları", "Hazırlık listesi"])

    with t1:
        for i, (baslik, metin) in enumerate(d.UMRE_ADIMLAR, 1):
            with st.container(border=True):
                st.markdown(f"**{i}. {baslik}**")
                st.write(metin)

    with t2:
        dua_block("Umre niyeti", *d.UMRE_NIYET)
        dua_block("Telbiye", *d.TELBIYE)

    with t3:
        for baslik, ar, ok, an in d.TAVAF_DUALARI:
            dua_block(baslik, ar, ok, an)
        st.info(d.TAVAF_NOT)

    with t4:
        for baslik, ar, ok, an in d.SAY_DUALARI:
            dua_block(baslik, ar, ok, an)
        st.info(d.SAY_NOT)

    with t5:
        isaretli = set(get_prog("umre_hazirlik", []))
        yeni = set()
        for i, madde in enumerate(d.UMRE_KONTROL):
            if st.checkbox(madde, value=i in isaretli, key=f"umre_k_{i}"):
                yeni.add(i)
        if yeni != isaretli:
            set_prog("umre_hazirlik", sorted(yeni))
        st.progress(len(yeni) / len(d.UMRE_KONTROL), text=f"{len(yeni)}/{len(d.UMRE_KONTROL)} hazır")


# ======================================================================
# modules/rehber.py
# ======================================================================
# Mekke ve Medine gezi rehberi sayfaları.



def _sayfa(baslik: str, yerler: list, adab_anahtar: str):
    st.title(baslik)
    st.caption("Harita konumları yaklaşıktır. Ziyaret saatleri ve kurallar değişebilir, gitmeden önce güncel bilgi alın.")
    t1, t2, t3 = st.tabs(["Gezilecek yerler", "Harita", "Adab ve ipuçları"])
    with t1:
        for y in yerler:
            with st.expander(y["ad"]):
                st.write(y["not"])
                st.info(f"İpucu: {y['ipucu']}")
    with t2:
        st.map(pd.DataFrame(yerler)[["lat", "lon"]], zoom=11 if adab_anahtar == "mekke" else 11)
        st.table({"Yer": [y["ad"] for y in yerler]})
    with t3:
        for m in ADAB[adab_anahtar]:
            st.markdown(f"- {m}")


def render_mekke():
    _sayfa("🕋 Mekke Gezi Rehberi", MEKKE, "mekke")


def render_medine():
    _sayfa("🌴 Medine Gezi Rehberi", MEDINE, "medine")


# ======================================================================
# modules/dualar.py
# ======================================================================
def render_dualar():
    st.title("🤲 Günlük Dualar")
    st.write("Günlük hayatta sık okunan dualar. Arapçasını, okunuşunu ve anlamını birlikte öğrenin.")
    ara = st.text_input("Ara")
    for baslik, ar, ok, an in DUALAR:
        if ara and ara.lower() not in (baslik + ok + an).lower():
            continue
        dua_block(baslik, ar, ok, an)


# ======================================================================
# modules/sureler.py
# ======================================================================
def render_sureler():
    st.title("🌙 Kısa Sûreler")
    st.write("Namazda okunan ve ezberlenen sûreleri meal ve sesle öğrenin. Ayetleri tek tek dinleyip tekrar edin.")

    secenekler = [f"{ad} ({no})" for no, ad in KISA_SURELER.items()]
    numaralar = list(KISA_SURELER.keys())
    secim = st.selectbox("Sûre seçin", secenekler)
    no = numaralar[secenekler.index(secim)]

    ezber = set(get_prog("ezber", []))
    ezberlendi = st.checkbox("Ezberledim", value=no in ezber, key=f"ezber_{no}")
    if ezberlendi and no not in ezber:
        ezber.add(no)
        set_prog("ezber", sorted(ezber))
    elif not ezberlendi and no in ezber:
        ezber.discard(no)
        set_prog("ezber", sorted(ezber))
    st.progress(len(ezber) / len(KISA_SURELER), text=f"Ezberlenen sûre: {len(ezber)}/{len(KISA_SURELER)}")

    kari = kari_sec()
    try:
        with st.spinner("Sûre yükleniyor..."):
            veri = ayet_yukle(f"/surah/{no}", kari)
        ar, tr, ses = (v["ayahs"] for v in veri)
        sure = veri[0]
    except Exception:
        st.error("Sûre yüklenemedi. İnternet bağlantınızı kontrol edip sayfayı yenileyin.")
        return

    # sure bilgisini ayetlere ekle (ortak fonksiyon için)
    for a in ar:
        a["surah"] = {"number": sure["number"], "englishName": sure["englishName"]}
    ayet_listesi(ar, tr, ses, sayfa_boyutu=8, key=f"sure{no}")


# ======================================================================
# modules/kible.py
# ======================================================================
KABE = (21.4225, 39.8262)

SEHIRLER = {
    "İstanbul": (41.0082, 28.9784), "Ankara": (39.9334, 32.8597), "İzmir": (38.4237, 27.1428),
    "Bursa": (40.1885, 29.0610), "Antalya": (36.8969, 30.7133), "Konya": (37.8746, 32.4932),
    "Adana": (37.0000, 35.3213), "Gaziantep": (37.0662, 37.3833), "Kayseri": (38.7312, 35.4787),
    "Trabzon": (41.0027, 39.7168), "Erzurum": (39.9000, 41.2700), "Diyarbakır": (37.9144, 40.2306),
    "Samsun": (41.2867, 36.3300), "Van": (38.4891, 43.4089), "Edirne": (41.6771, 26.5557),
    "Mekke": (21.3891, 39.8579), "Medine": (24.4709, 39.6122),
}


def kible_acisi(lat, lon):
    f1, f2 = radians(lat), radians(KABE[0])
    dl = radians(KABE[1] - lon)
    y = sin(dl) * cos(f2)
    x = cos(f1) * sin(f2) - sin(f1) * cos(f2) * cos(dl)
    aci = (degrees(atan2(y, x)) + 360) % 360
    a = sin((f2 - f1) / 2) ** 2 + cos(f1) * cos(f2) * sin(dl / 2) ** 2
    mesafe = 2 * 6371 * asin(sqrt(a))
    return aci, mesafe


def _yon(aci):
    adlar = ["Kuzey", "Kuzeydoğu", "Doğu", "Güneydoğu", "Güney", "Güneybatı", "Batı", "Kuzeybatı"]
    return adlar[int((aci + 22.5) // 45) % 8]


def render_kible():
    st.title("🧭 Kıble Yönü")
    st.write("Bulunduğunuz yerden Kâbe'ye olan yönü hesaplayın. Telefon pusulanızla birlikte kullanabilirsiniz.")
    mod = st.radio("Konum", ["Şehir seç", "Koordinat gir"], horizontal=True)
    if mod == "Şehir seç":
        sehir = st.selectbox("Şehir", list(SEHIRLER), index=0)
        lat, lon = SEHIRLER[sehir]
    else:
        c1, c2 = st.columns(2)
        lat = c1.number_input("Enlem", -90.0, 90.0, 41.0082, format="%.4f")
        lon = c2.number_input("Boylam", -180.0, 180.0, 28.9784, format="%.4f")
    aci, mesafe = kible_acisi(lat, lon)
    c1, c2, c3 = st.columns(3)
    c1.metric("Kıble açısı", f"{aci:.1f}°")
    c2.metric("Yön", _yon(aci))
    c3.metric("Kâbe'ye mesafe", f"{mesafe:,.0f} km".replace(",", "."))
    st.markdown(
        f"""
<div style="display:flex;justify-content:center;margin:16px 0">
  <div style="width:240px;height:240px;border-radius:50%;border:6px solid #1b7f5a;position:relative;display:grid;place-items:center">
    <span style="position:absolute;top:6px;font-weight:700">K</span>
    <span style="position:absolute;bottom:6px;font-weight:700">G</span>
    <span style="position:absolute;left:10px;font-weight:700">B</span>
    <span style="position:absolute;right:10px;font-weight:700">D</span>
    <div style="width:0;height:0;transform:rotate({aci}deg);position:relative">
      <div style="position:absolute;left:-6px;top:-100px;width:12px;height:100px;background:#1b7f5a;border-radius:6px 6px 0 0"></div>
      <div style="position:absolute;left:-14px;top:-114px;border:14px solid transparent;border-bottom:22px solid #1b7f5a;border-top:0"></div>
    </div>
  </div>
</div>
<div style="text-align:center">Okun ucu, kuzeyden saat yönünde <b>{aci:.1f}°</b> kıble yönünü gösterir.</div>
""",
        unsafe_allow_html=True,
    )
    st.caption("Hesap büyük daire yöntemiyle yapılır. Mıknatıslı pusulalarda manyetik sapmayı hesaba katın.")


# ======================================================================
# modules/hatim.py
# ======================================================================
def render_hatim():
    st.title("✅ Hatim Takibi")
    st.write("Okuduğunuz cüzleri işaretleyin, hatim ilerlemenizi görün.")
    okunan = set(get_prog("hatim", []))
    yeni = set()
    for i in range(0, 30, 6):
        cols = st.columns(6)
        for col, (no, ad, _, ay) in zip(cols, CUZLER[i:i + 6]):
            with col:
                if st.checkbox(f"{no}. Cüz", value=no in okunan, key=f"hatim_{no}", help=f"{ad} {ay}"):
                    yeni.add(no)
    if yeni != okunan:
        set_prog("hatim", sorted(yeni))
    st.progress(len(yeni) / 30, text=f"{len(yeni)}/30 cüz okundu")
    if len(yeni) == 30:
        st.success("Hatmi tamamladınız, Allah kabul etsin! 🤲")
        if st.button("Yeni hatim başlat"):
            set_prog("hatim", [])
            st.rerun()


# ======================================================================
# Tecvid dersleri
# ======================================================================
TECVID = [
    {
        "id": "med", "baslik": "Med (uzatma)",
        "ozet": "Med harfleri (ا و ي) sesi uzatır. Uzatma süresi hareke (bir parmağı açıp kapatma süresi) ile ölçülür.",
        "kurallar": [
            {"ad": "Medd-i tabiî (asli)", "tanim": "Üstünden sonra elif, esreden sonra sakin ye, ötreden sonra sakin vav gelir ve sonrasında hemze veya sukun yoktur. Süresi 2 harekedir; ne eksik ne fazla.",
             "ornek": ["قَالَ", "يَقُولُ", "قِيلَ"]},
            {"ad": "Medd-i muttasıl", "tanim": "Med harfinden sonra aynı kelimede hemze gelir. Okumak vâciptir; 4-5 hareke uzatılır.",
             "ornek": ["جَآءَ", "ٱلسَّمَآءِ"]},
            {"ad": "Medd-i munfasıl", "tanim": "Med harfi bir kelimenin sonunda, hemze sonraki kelimenin başındadır. Çoğu okuyuş şeklinde 4-5 hareke uzatılır.",
             "ornek": ["إِنَّآ أَعْطَيْنَٰكَ", "يَـٰٓأَيُّهَا ٱلنَّاسُ"]},
            {"ad": "Medd-i lâzım", "tanim": "Med harfinden sonra aynı kelimede sükûnlu veya şeddeli harf gelir. Her zaman 6 hareke uzatılır.",
             "ornek": ["ٱلضَّآلِّينَ", "ٱلْحَآقَّةُ"]},
            {"ad": "Medd-i ârız", "tanim": "Med harfinden sonra gelen harf, ayet sonunda durulduğu için sükûn alır. Vakıfta 2, 4 veya 6 hareke uzatılır; geçerken uzatılmaz.",
             "ornek": ["نَسْتَعِينُ", "ٱلرَّحِيمِ"]},
            {"ad": "Medd-i lîn", "tanim": "Fetha ile okunan harften sonra sükûnlu vav veya ye gelir ve durulur. Vakıfta 2, 4 veya 6 hareke uzatılır.",
             "ornek": ["قُرَيْشٍ", "خَوْفٍ"]},
        ],
        "not": "Muttasıl ve munfasıl med süreleri okuma ekollerine ve rivayetlere göre 4, 5 hatta 6 hareke arasında değişebilir. Hocanızın öğrettiği şekli esas alın.",
    },
    {
        "id": "nun", "baslik": "Nun-ı sâkin ve tenvin",
        "ozet": "Sükûnlu nun (نْ) veya tenvinden (ـً ـٍ ـٌ) sonra gelen harfe göre dört şekilde okunur.",
        "kurallar": [
            {"ad": "İzhâr (açık okuma)", "harfler": "ء ه ع ح غ خ (altı boğaz harfi)",
             "tanim": "Nun veya tenvin, sonraki boğaz harfi yüzünden gunnesiz ve net okunur.",
             "ornek": ["أَنْعَمْتَ", "مَنْ ءَامَنَ", "مِنْ خَيْرٍ", "كُفُوًا أَحَدٌ"]},
            {"ad": "İdgâm bi-gunne (genizden birleştirme)", "harfler": "ي ن م و (يَنْمُو)",
             "tanim": "Nun veya tenvin sonraki harfe katılır ve 2 hareke gunne yapılır.",
             "ornek": ["فَمَن يَعْمَلْ", "مِن مَّآءٍ", "مِن وَالٍ", "يَوْمَئِذٍ يَصْدُرُ"],
             "ipucu": "Aynı kelimede nun'dan sonra ye veya vav gelirse idgâm olmaz, izhâr yapılır (ٱلدُّنْيَا, بُنْيَٰنٌ gibi)."},
            {"ad": "İdgâm bilâ-gunne (gunnesiz birleştirme)", "harfler": "ل ر",
             "tanim": "Nun veya tenvin lâm ya da râ'ya gunnesiz katılır.",
             "ornek": ["مِّن رَّبِّهِمْ", "هُدًى لِّلْمُتَّقِينَ", "غَفُورٌ رَّحِيمٌ"]},
            {"ad": "İklâb (çevirme)", "harfler": "ب",
             "tanim": "Nun veya tenvin mim sesine çevrilir ve dudaklar kapanmadan gunneyle okunur.",
             "ornek": ["مِنۢ بَعْدِ", "سَمِيعٌۢ بَصِيرٌ", "أَنۢبِئْهُم"]},
            {"ad": "İhfâ (gizleme)", "harfler": "ت ث ج د ذ ز س ش ص ض ط ظ ف ق ك (15 harf)",
             "tanim": "Nun veya tenvin izhâr ile idgâm arasında bir hâlde, gunneyle gizlenerek okunur.",
             "ornek": ["أَنتُمْ", "مِن قَبْلُ", "مَن دَسَّىٰهَا", "مُنذِرٌ", "عَذَابًا شَدِيدًا"],
             "ipucu": "Ezber beyti: صِفْ ذَا ثَنَا كَمْ جَادَ شَخْصٌ قَدْ سَمَا دُمْ طَيِّبًا زِدْ فِي تُقًى ضَعْ ظَالِمَا"},
        ],
        "not": "Altı izhâr harfi, dört idgâm bi-gunne harfi (yenmû), iki idgâm bilâ-gunne harfi (lâm, râ), bir iklâb harfi (be) ve on beş ihfâ harfi toplam 28 harfi kapsar.",
    },
    {
        "id": "mim", "baslik": "Mim-i sâkin",
        "ozet": "Sükûnlu mimden (مْ) sonra gelen harfe göre üç şekilde okunur.",
        "kurallar": [
            {"ad": "İhfâ-i şefevî", "harfler": "ب",
             "tanim": "Mim, be harfinden önce gunneyle gizlenerek okunur, dudaklar tam kapanmaz.",
             "ornek": ["تَرْمِيهِم بِحِجَارَةٍ"]},
            {"ad": "İdgâm-ı misleyn (şefevî)", "harfler": "م",
             "tanim": "Mim'den sonra mim gelirse ikisi birleşir, 2 hareke gunne yapılır.",
             "ornek": ["لَهُم مَّا يَشَآءُونَ"]},
            {"ad": "İzhâr-ı şefevî", "harfler": "ب ve م dışındaki 26 harf",
             "tanim": "Mim net okunur. Vav ve fe harflerinden önce mim'i gizlememeye özen gösterilir.",
             "ornek": ["عَلَيْهِمْ غَيْرِ"]},
        ],
    },
    {
        "id": "gunne", "baslik": "Gunne ve şedde",
        "ozet": "Şeddeli nun (نّ) ve şeddeli mim (مّ) her zaman 2 hareke genizden gunneyle okunur.",
        "kurallar": [
            {"ad": "Gunne", "tanim": "Nun ve mim şeddeli olduğunda ses geniz yolundan 2 hareke süreyle uzatılır.",
             "ornek": ["إِنَّ", "ثُمَّ", "ٱلْجِنَّةِ", "ٱلنَّاسِ"]},
        ],
    },
    {
        "id": "kalkale", "baslik": "Kalkale",
        "ozet": "Sükûnlu olan ق ط ب ج د harflerinde (قُطْبُ جَدٍّ) sesin hafifçe sekmesi.",
        "kurallar": [
            {"ad": "Kalkale harfleri", "harfler": "ق ط ب ج د",
             "tanim": "Bu harfler sükûnluyken, kelime ortasında da sonunda da, hafifçe zıplatılarak okunur. Vakıfta kalkale daha belirgindir.",
             "ornek": ["ٱلْفَلَقِ", "أَحَدٌ", "يَقْطَعُونَ", "ٱلْأَبْتَرُ", "يَجْعَلُونَ"]},
        ],
    },
    {
        "id": "lafza", "baslik": "Lafza-i Celâl ve Râ",
        "ozet": "Allah lafzındaki lâm ve râ harfi, öncesindeki harekeye göre kalın veya ince okunur.",
        "kurallar": [
            {"ad": "Lafza-i Celâl (Allah)", "tanim": "Öncesinde fetha veya ötre varsa lâm kalın okunur. Öncesinde esre varsa ince okunur.",
             "ornek": ["قُلْ هُوَ ٱللَّهُ", "إِنَّ ٱللَّهَ", "بِسْمِ ٱللَّهِ", "لِلَّهِ"],
             "ipucu": "Kalın: قُلْ هُوَ ٱللَّهُ, إِنَّ ٱللَّهَ. İnce: بِسْمِ ٱللَّهِ, لِلَّهِ."},
            {"ad": "Râ harfi", "tanim": "Fetha veya ötreli râ kalın okunur. Esreli râ ince okunur. Sükûnlu râ'dan önce esre varsa ince, fetha veya ötre varsa kalın okunur.",
             "ornek": ["رَبِّ", "رِجَالٌ", "فِرْعَوْنَ", "قُرْآنٌ"]},
            {"ad": "Kalın harfler (hurûf-ı müstaliye)", "harfler": "خ ص ض غ ط ق ظ (خُصَّ ضَغْطٍ قِظْ)",
             "tanim": "Bu yedi harf her zaman kalın okunur."},
        ],
    },
    {
        "id": "vakf", "baslik": "Vakıf işaretleri",
        "ozet": "Mushaflardaki küçük işaretler, nerede durulacağını ve nerede durulmayacağını gösterir.",
        "kurallar": [
            {"ad": "م  Vakf-ı lâzım", "tanim": "Durulması gereken yer. Geçilirse anlam bozulabilir."},
            {"ad": "ط  Vakf-ı mutlak", "tanim": "Cümle bitmiştir, durmak güzeldir."},
            {"ad": "ج  Vakf-ı câiz", "tanim": "Durmak da geçmek de caizdir."},
            {"ad": "ز  Vakf-ı mücevvez", "tanim": "Durmak caiz, geçmek daha iyidir."},
            {"ad": "ص  Vakf-ı murahhas", "tanim": "Zorunlu olunca durulabilir, geçmek daha iyidir."},
            {"ad": "لا  Vakf yapılmaz", "tanim": "Burada durulmaz. Ayet sonunda geliyorsa durulabilir."},
            {"ad": "∴  Muʿânaka", "tanim": "Üç noktalı iki yerden birinde durulur; ikisinde birden durulmaz."},
        ],
        "not": "Bu işaretlerin yazılışı ve bazı anlamları mushaf baskısına göre farklılık gösterebilir (örneğin Medine mushafındaki صلى ve قلى). Kullandığınız mushafın başındaki açıklamaya bakın.",
    },
]

# (soru, Arapça metin, doğru, [yanlışlar], açıklama)
TECVID_SORULAR = [
    ("Bu kelimedeki med hangisidir?", "قَالَ", "Medd-i tabiî", ["Medd-i muttasıl", "Medd-i lâzım", "Medd-i lîn"], "Elif'ten sonra hemze ya da sükûn yok; 2 hareke uzatılır."),
    ("Bu kelimedeki med hangisidir?", "جَآءَ", "Medd-i muttasıl", ["Medd-i tabiî", "Medd-i munfasıl", "Medd-i ârız"], "Med harfinden sonra aynı kelimede hemze var."),
    ("Bu ifadedeki med hangisidir?", "إِنَّآ أَعْطَيْنَٰكَ", "Medd-i munfasıl", ["Medd-i muttasıl", "Medd-i lâzım", "Medd-i tabiî"], "Med harfi bir kelimenin sonunda, hemze sonraki kelimenin başında."),
    ("Bu kelimedeki med hangisidir?", "ٱلضَّآلِّينَ", "Medd-i lâzım", ["Medd-i tabiî", "Medd-i lîn", "Medd-i munfasıl"], "Med harfinden sonra şeddeli harf var; 6 hareke uzatılır."),
    ("Bu kelimedeki med hangisidir?", "قُرَيْشٍ", "Medd-i lîn", ["Medd-i tabiî", "Medd-i lâzım", "Medd-i muttasıl"], "Fetha ile okunan harften sonra sükûnlu ye var."),
    ("Medd-i lâzım kaç hareke uzatılır?", "", "6 hareke", ["2 hareke", "3 hareke", "1 hareke"], "Medd-i lâzım her zaman 6 hareke uzatılır."),
    ("Medd-i tabiî kaç hareke uzatılır?", "", "2 hareke", ["4 hareke", "6 hareke", "8 hareke"], "Tabiî med 2 hareke, yani kısa ve doğal bir uzatmadır."),
    ("Bu ifadede hangi kural uygulanır?", "أَنْعَمْتَ", "İzhâr", ["İdgâm", "İklâb", "İhfâ"], "Nun sâkinden sonra boğaz harfi (ع) gelmiş."),
    ("Bu ifadede hangi kural uygulanır?", "فَمَن يَعْمَلْ", "İdgâm bi-gunne", ["İzhâr", "İdgâm bilâ-gunne", "İklâb"], "Nun'dan sonra ye (ي) gelmiş."),
    ("Bu ifadede hangi kural uygulanır?", "مِّن رَّبِّهِمْ", "İdgâm bilâ-gunne", ["İdgâm bi-gunne", "İhfâ", "İzhâr"], "Nun'dan sonra râ (ر) gelmiş; gunnesiz birleşir."),
    ("Bu ifadede hangi kural uygulanır?", "سَمِيعٌۢ بَصِيرٌ", "İklâb", ["İzhâr", "İhfâ", "İdgâm bi-gunne"], "Tenvinden sonra be (ب) gelmiş; mim'e çevrilir."),
    ("Bu ifadede hangi kural uygulanır?", "أَنتُمْ", "İhfâ", ["İzhâr", "İklâb", "İdgâm bilâ-gunne"], "Nun'dan sonra te (ت) gelmiş."),
    ("Bu ifadede hangi kural uygulanır?", "مِن قَبْلُ", "İhfâ", ["İzhâr", "İdgâm bi-gunne", "İklâb"], "Nun'dan sonra kaf (ق) gelmiş."),
    ("Bu ifadede hangi kural uygulanır?", "مِنْ هَادٍ", "İzhâr", ["İhfâ", "İklâb", "İdgâm bilâ-gunne"], "Nun'dan sonra he (ه) gelmiş."),
    ("Mim-i sâkin için hangisi doğrudur?", "تَرْمِيهِم بِحِجَارَةٍ", "İhfâ-i şefevî", ["İdgâm-ı misleyn", "İzhâr-ı şefevî", "İklâb"], "Mim'den sonra be (ب) gelmiş."),
    ("Mim-i sâkin için hangisi doğrudur?", "لَهُم مَّا يَشَآءُونَ", "İdgâm-ı misleyn", ["İhfâ-i şefevî", "İzhâr-ı şefevî", "İklâb"], "Mim'den sonra mim gelmiş."),
    ("Mim-i sâkin için hangisi doğrudur?", "عَلَيْهِمْ غَيْرِ", "İzhâr-ı şefevî", ["İhfâ-i şefevî", "İdgâm-ı misleyn", "İdgâm bi-gunne"], "Mim'den sonra gayn (غ) gelmiş; mim net okunur."),
    ("Kalkale harfleri hangileridir?", "", "ق ط ب ج د", ["ء ه ع ح غ خ", "ي ن م و", "ل ر"], "Kalkale harfleri: قُطْبُ جَدٍّ."),
    ("Aşağıdaki hangi harf grubu izhâr harfleridir?", "", "ء ه ع ح غ خ", ["ق ط ب ج د", "ي ن م و", "ت ث ج د ذ"], "Altı boğaz harfi izhâr harfleridir."),
    ("İdgâm bi-gunne harfleri hangisidir?", "", "ي ن م و", ["ل ر", "ء ه ع", "ق ط ب"], "İdgâm bi-gunne harfleri يَنْمُو kelimesinde toplanır."),
    ("İhfâ harflerinin sayısı kaçtır?", "", "15", ["6", "4", "10"], "İhfâ harfleri 15 tanedir."),
    ("Şeddeli nun ve mimde ne yapılır?", "إِنَّ", "2 hareke gunne", ["Kalkale", "İklâb", "Uzatma yapılmaz"], "Şeddeli nun ve mim her zaman gunneyle okunur."),
    ("Bu ifadedeki Allah lafzı nasıl okunur?", "قُلْ هُوَ ٱللَّهُ", "Kalın (lâm kalın)", ["İnce (lâm ince)", "Gunneli", "Kalkaleli"], "Önceki harf ötreli olduğu için lâm kalın okunur."),
    ("Bu ifadedeki Allah lafzı nasıl okunur?", "بِسْمِ ٱللَّهِ", "İnce (lâm ince)", ["Kalın (lâm kalın)", "Gunneli", "Kalkaleli"], "Önceki harf esreli olduğu için lâm ince okunur."),
    ("Bu işaret ne anlama gelir?", "م", "Vakf-ı lâzım (durulmalı)", ["Vakf-ı mutlak", "Vakf yapılmaz", "Vakf-ı câiz"], "م işareti durulması gereken yeri gösterir."),
    ("Bu işaret ne anlama gelir?", "لا", "Burada durulmaz", ["Durmak şarttır", "Durmak güzeldir", "Sadece uzatma yapılır"], "Lâ işareti, ayet sonu olmadıkça durulmayacağını gösterir."),
]


def _tecvid_ders():
    ogrenilen = set(get_prog("tecvid_ogrenildi", []))
    st.progress(len(ogrenilen) / len(TECVID), text=f"Öğrenilen konu: {len(ogrenilen)}/{len(TECVID)}")
    adlar = [k["baslik"] for k in TECVID]
    secim = st.selectbox("Konu seçin", adlar)
    konu = TECVID[adlar.index(secim)]
    st.write(konu["ozet"])
    for k in konu["kurallar"]:
        with st.container(border=True):
            st.markdown(f"**{k['ad']}**")
            if k.get("harfler"):
                st.markdown(f"Harfler: **{k['harfler']}**")
            st.write(k["tanim"])
            for ar in k.get("ornek", []):
                c1, c2 = st.columns([2, 3])
                with c1:
                    arabic(ar, 1.8, center=True)
                with c2:
                    st.markdown(f"<div style='padding-top:14px;opacity:.8'><i>{okunus(ar)}</i></div>", unsafe_allow_html=True)
            if k.get("ipucu"):
                st.info(k["ipucu"])
    if konu.get("not"):
        st.caption(konu["not"])
    if st.checkbox("Bu konuyu öğrendim", value=konu["id"] in ogrenilen, key=f"tecvid_ok_{konu['id']}"):
        ogrenilen.add(konu["id"])
    else:
        ogrenilen.discard(konu["id"])
    if ogrenilen != set(get_prog("tecvid_ogrenildi", [])):
        set_prog("tecvid_ogrenildi", sorted(ogrenilen))


def _tecvid_test():
    ss = st.session_state
    ss.setdefault("tq_dogru", 0)
    ss.setdefault("tq_toplam", 0)
    ss.setdefault("tq_n", 0)
    if "tq_i" not in ss:
        ss.tq_i = random.randrange(len(TECVID_SORULAR))
        ss.tq_kontrol = False
    en_iyi = get_prog("tecvid_en_iyi", 0)
    c1, c2, c3 = st.columns(3)
    c1.metric("Doğru", ss.tq_dogru)
    c2.metric("Toplam", ss.tq_toplam)
    c3.metric("En iyi doğru sayısı", en_iyi)

    soru, ar, dogru, yanlis, aciklama = TECVID_SORULAR[ss.tq_i]
    secenek = [dogru] + yanlis
    random.Random(ss.tq_i * 100 + ss.tq_n).shuffle(secenek)
    st.markdown(f"**{soru}**")
    if ar:
        arabic(ar, 2.6, center=True)
    secim = st.radio("Cevabınız", secenek, index=None, key=f"tq_r_{ss.tq_i}_{ss.tq_n}", label_visibility="collapsed")
    if not ss.tq_kontrol:
        if st.button("Kontrol et", disabled=secim is None, key="tq_k"):
            ss.tq_kontrol = True
            ss.tq_toplam += 1
            ss.tq_sonuc = secim == dogru
            ss.tq_dogru += int(ss.tq_sonuc)
            if ss.tq_dogru > en_iyi:
                set_prog("tecvid_en_iyi", ss.tq_dogru)
            st.rerun()
    else:
        if ss.tq_sonuc:
            st.success(f"Doğru! {aciklama}")
        else:
            st.error(f"Yanlış. Doğru cevap: {dogru}. {aciklama}")
        if st.button("Sonraki soru", key="tq_s"):
            ss.tq_i = random.randrange(len(TECVID_SORULAR))
            ss.tq_n += 1
            ss.tq_kontrol = False
            st.rerun()
    if st.button("Skoru sıfırla", key="tq_sf"):
        ss.tq_dogru = 0
        ss.tq_toplam = 0
        st.rerun()


def render_tecvid():
    st.title("🎓 Tecvid Dersleri")
    st.caption("Kur'an'ı kurallarına uygun okumak için temel tecvid bilgileri. Ayrıntılar ve doğru telaffuz için bir hocadan ders almanız önerilir.")
    t1, t2 = st.tabs(["Dersler", "Test"])
    with t1:
        _tecvid_ders()
    with t2:
        _tecvid_test()


# ======================================================================
# modules/home.py
# ======================================================================
# Ana panel, kart menüleri ve sayfa yönlendirme.


CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Amiri:wght@400;700&display=swap');
.ar{font-family:'Amiri','Scheherazade New','Traditional Arabic',serif;direction:rtl;line-height:2;}

/* başlık bandı */
.hero{background:linear-gradient(135deg,#0f5c3f 0%,#1b7f5a 60%,#2a9a72 100%);color:#fff;border-radius:20px;padding:26px 28px;margin-bottom:18px;position:relative;overflow:hidden}
.hero::after{content:"﷽";position:absolute;right:18px;top:-6px;font-family:'Amiri',serif;font-size:5.5rem;opacity:.13;line-height:1.3;pointer-events:none}
.hero h1{margin:0;color:#fff;font-size:1.9rem;padding:0}
.hero p{margin:6px 0 0;opacity:.92;font-size:1rem}

/* ilerleme özeti */
.oz{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin:4px 0 4px}
.oz-k{border:1px solid rgba(128,128,128,.28);border-radius:14px;padding:10px 14px;background:rgba(128,128,128,.06);display:flex;flex-direction:column;gap:1px}
.oz-k span{font-size:.78rem;opacity:.7;text-transform:uppercase;letter-spacing:.05em;font-weight:700}
.oz-k b{font-size:1.55rem;line-height:1.2}
.oz-k small{opacity:.6;font-size:.78rem}

/* bölüm başlıkları */
.grup{display:flex;align-items:center;gap:10px;margin:26px 0 10px;font-weight:800;font-size:1.05rem}
.grup i{display:block;width:10px;height:10px;border-radius:3px;background:var(--c)}

/* tıklanabilir kartlar */
[class*="st-key-kart_"]{box-sizing:border-box;position:relative;gap:0!important;border:1px solid rgba(128,128,128,.28);border-radius:16px;padding:14px 16px;background:rgba(128,128,128,.06);transition:transform .14s ease,box-shadow .14s ease,border-color .14s ease;cursor:pointer;height:100%}
[class*="st-key-kart_"]:hover{transform:translateY(-3px);border-color:var(--c);box-shadow:0 8px 20px color-mix(in srgb,var(--c) 24%,transparent)}
[class*="st-key-kart_"]:active{transform:translateY(-1px) scale(.992)}
[class*="st-key-kart_"]:has(button:focus-visible){outline:2px solid var(--c);outline-offset:2px}
[class*="st-key-kart_"] [class*="st-key-git_"]{position:absolute;inset:0;margin:0;width:100%;height:100%;z-index:5}
[class*="st-key-kart_"] [class*="st-key-git_"] [data-testid="stButton"],
[class*="st-key-kart_"] [class*="st-key-git_"] button{width:100%;height:100%;min-height:0;opacity:0;cursor:pointer}
.kt{display:flex;align-items:center;gap:14px}
.kt-ic{flex:none;width:54px;height:54px;display:grid;place-items:center;font-size:1.75rem;border-radius:15px;background:color-mix(in srgb,var(--c) 16%,transparent)}
.kt-b{min-width:0}
.kt-t{font-weight:800;font-size:1.02rem;line-height:1.25}
.kt-d{opacity:.68;font-size:.85rem;margin-top:3px;line-height:1.35}
/* elifba yolu */
.eys{display:flex;flex-wrap:wrap;gap:8px;margin:6px 0 14px}
.eyn{width:38px;height:38px;border-radius:50%;display:grid;place-items:center;font-weight:800;background:rgba(128,128,128,.2)}
.eyn.open{background:#1b7f5a;color:#fff}
.eyn.done{background:#e5a500;color:#fff}
.eyn.lock{opacity:.55}
.eyn.sel{outline:3px solid #2b70c9;outline-offset:2px}
.eyh{display:flex;align-items:center;gap:14px;flex-wrap:wrap;padding:4px 0}
.eyh-a{font-size:1.9rem;direction:rtl;min-width:7.5rem}
.kt-go{margin-left:auto;flex:none;font-size:1.7rem;line-height:1;opacity:.3;transition:transform .14s ease,opacity .14s ease,color .14s ease}
[class*="st-key-kart_"]:hover .kt-go{opacity:1;color:var(--c);transform:translateX(4px)}
</style>
"""

# anahtar: (simge, başlık, açıklama, işlev adı). Sıra, kenar çubuğu menüsünün de sırasıdır.
KARTLAR = {
    "elifba": ("🔤", "Elifba", "Aşama aşama harflerden kelimelere", "render_elifba"),
    "cuzler": ("📖", "Kur'an Cüzler", "30 cüz, okunuş, meal ve dinleme", "render_cuzler"),
    "tecvid": ("🎓", "Tecvid Dersleri", "Med, nun sâkin, kalkale ve test", "render_tecvid"),
    "sureler": ("🌙", "Kısa Sûreler", "Ezber için sûre, meal ve ses", "render_sureler"),
    "hatim": ("✅", "Hatim Takibi", "Okunan cüzleri işaretle", "render_hatim"),
    "namaz": ("🕌", "Namaz Vakitleri", "81 il için günlük vakitler", "render_namaz"),
    "esma": ("✨", "Esmâ-ül Hüsnâ", "99 isim, kartlar ve test", "render_esma"),
    "zikir": ("📿", "Günlük Zikir", "Zikirmatik ve günlük hedefler", "render_zikir"),
    "dualar": ("🤲", "Günlük Dualar", "Arapça, okunuş ve anlam", "render_dualar"),
    "kible": ("🧭", "Kıble Yönü", "Şehrinize göre kıble açısı", "render_kible"),
    "umre": ("🕋", "Umre", "Tavaf ve sa'y duaları, adımlar", "render_umre"),
    "mekke": ("🌇", "Mekke Gezi Rehberi", "Gezilecek yerler ve harita", "render_mekke"),
    "medine": ("🌴", "Medine Gezi Rehberi", "Ziyaret yerleri ve harita", "render_medine"),
}

# (bölüm adı, renk, kart anahtarları)
GRUPLAR = [
    ("Kur'an öğren", "#1b7f5a", ["elifba", "cuzler", "tecvid", "sureler", "hatim"]),
    ("Günlük ibadet", "#2b70c9", ["namaz", "esma", "zikir", "dualar", "kible"]),
    ("Umre ve kutsal şehirler", "#b8860b", ["umre", "mekke", "medine"]),
]


def _git(sayfa):
    kaydet_bulut()
    ss = st.session_state
    if ss.get("sayfa", "ana") != sayfa:
        ss["onceki"] = ss.get("sayfa", "ana")
    ss.sayfa = sayfa


def _gezinti(anahtar):
    """Sayfanın üstünde ve altında: Ana sayfa ve önceki sayfaya dön düğmeleri."""
    onceki = st.session_state.get("onceki", "ana")
    if onceki not in KARTLAR or onceki == st.session_state.get("sayfa"):
        onceki = "ana"
    c1, c2, _ = st.columns([1, 1, 2])
    if onceki != "ana":
        c1.button(f"← {KARTLAR[onceki][1]}", key=f"nav_geri_{anahtar}", on_click=_git, args=(onceki,), use_container_width=True, help="Önceki sayfa")
    c2.button("🏠 Ana sayfa", key=f"nav_ana_{anahtar}", on_click=_git, args=("ana",), use_container_width=True)


def _ozet():
    hatim = len(get_prog("hatim", []))
    esma = len(get_prog("esma_ezber", []))
    zikir = sum(get_prog("zikir", {}).get(today(), {}).values())
    sure = len(get_prog("ezber", []))
    kutular = [
        ("Hatim", f"{hatim}/30", "cüz okundu"),
        ("Ezber esma", f"{esma}/99", "isim"),
        ("Bugünkü zikir", str(zikir), "adet"),
        ("Ezber sûre", str(sure), "sûre"),
    ]
    st.markdown(
        '<div class="oz">' + "".join(f'<div class="oz-k"><span>{a}</span><b>{b}</b><small>{c}</small></div>' for a, b, c in kutular) + "</div>",
        unsafe_allow_html=True,
    )


def ana_sayfa():
    renk_css = "".join(f".st-key-kart_{k}{{--c:{renk}}}" for _, renk, anahtarlar in GRUPLAR for k in anahtarlar)
    st.markdown(f"<style>{renk_css}</style>", unsafe_allow_html=True)
    st.markdown(
        '<div class="hero"><h1>Kur\'an Öğreniyorum</h1>'
        "<p>Elifbadan hatme, namaz vakitlerinden umre rehberine tek yerde.</p></div>",
        unsafe_allow_html=True,
    )
    _ozet()
    for ad, renk, anahtarlar in GRUPLAR:
        st.markdown(f'<div class="grup" style="--c:{renk}"><i></i>{ad}</div>', unsafe_allow_html=True)
        for i in range(0, len(anahtarlar), 3):
            cols = st.columns(3)
            for col, k in zip(cols, anahtarlar[i:i + 3]):
                simge, baslik, aciklama, _ = KARTLAR[k]
                with col, st.container(key=f"kart_{k}"):
                    st.markdown(
                        f'<div class="kt"><div class="kt-ic">{simge}</div>'
                        f'<div class="kt-b"><div class="kt-t">{baslik}</div><div class="kt-d">{aciklama}</div></div>'
                        '<div class="kt-go">›</div></div>',
                        unsafe_allow_html=True,
                    )
                    st.button(baslik, key=f"git_{k}", on_click=_git, args=(k,))


def kayit_paneli():
    ss = st.session_state
    ss.setdefault("profil", "ben")
    st.text_input("Profil adı", key="profil", help="Harf, rakam, - ve _ kullanın. Her profilin ilerlemesi ayrı tutulur. Şifre değildir.")
    _yukle()
    durum = ss.get("_prog_durum")
    if durum == "bulut":
        st.caption("☁️ İlerleme GitHub'a kaydediliyor.")
        if ss.get("_prog_kirli"):
            st.button("☁️ Şimdi kaydet", on_click=kaydet_bulut, use_container_width=True)
        if ss.get("_prog_yaz_hata"):
            st.warning("GitHub'a yazılamadı: " + ss["_prog_yaz_hata"])
    elif durum == "hata":
        st.warning("GitHub'a bağlanılamadı, bu oturumda yalnızca yerel kayıt var. " + ss.get("_prog_hata", ""))
        if st.button("Yeniden dene", use_container_width=True):
            ss.pop("_prog_profil", None)
            st.rerun()
    else:
        st.caption("💾 İlerleme yalnızca yerel dosyaya kaydediliyor. Kalıcı kayıt için README'deki GitHub ayarını yapın.")


UYGULAMA_ADI = "Kur'an"

# Ana ekrana eklenince ve sekmede görünen ad ile simgeyi ayarlar (tarayıcı ve telefon için).
_ADI_JS = """
<script>
try {
  const AD = "Kur'an";
  const d = window.parent.document;
  d.title = AD;
  const meta = (n, c) => { let e = d.querySelector('meta[name="' + n + '"]'); if (!e) { e = d.createElement('meta'); e.name = n; d.head.appendChild(e); } e.content = c; };
  meta('application-name', AD);
  meta('apple-mobile-web-app-title', AD);
  meta('apple-mobile-web-app-capable', 'yes');
  meta('mobile-web-app-capable', 'yes');
  meta('theme-color', '#1b7f5a');
  const c = document.createElement('canvas'); c.width = c.height = 192;
  const x = c.getContext('2d');
  const g = x.createLinearGradient(0, 0, 192, 192); g.addColorStop(0, '#0f5c3f'); g.addColorStop(1, '#2a9a72');
  x.fillStyle = g; x.fillRect(0, 0, 192, 192);
  x.fillStyle = '#ffffff'; x.textAlign = 'center'; x.textBaseline = 'middle';
  x.font = 'bold 62px "Amiri","Noto Naskh Arabic","Traditional Arabic",serif';
  x.fillText('القرآن', 96, 100);
  const url = c.toDataURL('image/png');
  for (const rel of ['icon', 'apple-touch-icon']) {
    let l = d.querySelector('link[rel="' + rel + '"]');
    if (!l) { l = d.createElement('link'); l.rel = rel; d.head.appendChild(l); }
    l.href = url;
  }
} catch (e) {}
</script>
"""


def _uygulama_adi():
    try:
        import streamlit.components.v1 as components

        components.html(_ADI_JS, height=0)
    except Exception:
        pass


def main(islevler: dict):
    st.set_page_config(page_title=UYGULAMA_ADI, page_icon="📖", layout="wide")
    st.markdown(CSS, unsafe_allow_html=True)
    st.session_state.setdefault("sayfa", "ana")

    with st.sidebar:
        st.markdown(f"### 📖 {UYGULAMA_ADI}")
        st.button("🏠 Ana Sayfa", on_click=_git, args=("ana",), use_container_width=True)
        for k, (simge, baslik, _, _) in KARTLAR.items():
            st.button(
                f"{simge} {baslik}", key=f"menu_{k}", on_click=_git, args=(k,), use_container_width=True,
                type="primary" if st.session_state.sayfa == k else "secondary",
            )
        st.divider()
        kayit_paneli()
        _uygulama_adi()
    if st.session_state.get("_prog_kirli") and time.time() - st.session_state.get("_prog_son", 0) > GH_ARALIK:
        kaydet_bulut()

    sayfa = st.session_state.sayfa
    if sayfa == "ana":
        ana_sayfa()
    else:
        _gezinti("ust")
        islevler[KARTLAR[sayfa][3]]()
        st.divider()
        _gezinti("alt")



if __name__ == "__main__" or True:
    main(globals())
