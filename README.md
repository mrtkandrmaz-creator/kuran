# Kur'an Öğreniyorum

Tek dosyalık Streamlit uygulaması (`app.py`).

## Çalıştırma
    pip install -r requirements.txt
    streamlit run app.py

## GitHub'a yükleme ve yayınlama
1. GitHub'da yeni bir **özel (private)** depo açın.
2. `app.py`, `requirements.txt`, `.gitignore`, `.streamlit/config.toml` dosyalarını yükleyin.
3. share.streamlit.io adresinden depoyu seçip ana dosya olarak `app.py` ile yayınlayın.

## Kalıcı ilerleme kaydı (GitHub'a)
Ayarlanmazsa ilerleme sadece sunucudaki yerel dosyaya yazılır ve Streamlit Cloud yeniden başlayınca silinebilir.

1. GitHub > Settings > Developer settings > Personal access tokens > **Fine-grained tokens** > yeni token.
   - Repository access: sadece bu depo.
   - Permissions > Repository permissions > **Contents: Read and write**.
2. Streamlit Cloud'da uygulamanızın **Settings > Secrets** bölümüne şunları yazın:

       GITHUB_TOKEN = "github_pat_..."
       GITHUB_REPO = "kullanici-adiniz/depo-adiniz"
       GITHUB_BRANCH = "veri"

3. Yayınlayın. İlk kayıtta `veri` dalı kendiliğinden oluşturulur ve ilerlemeniz `progress/<profil>.json` dosyasında tutulur.

Notlar:
- Veri **ayrı bir dalda** tutulur. Uygulamanın dalıyla aynı dalı kullanmayın, yoksa her kayıtta Streamlit uygulamayı yeniden dağıtır.
- Depoyu özel tutun, ilerleme dosyaları depoda görünür.
- Profil adı bir şifre değildir. Uygulama bağlantısına sahip herkes bir profil adı yazarak o profilin ilerlemesini görebilir. Bağlantıyı paylaşmayın veya Streamlit'in "Sadece davetliler" erişimini açın.
- Zikir sayımı en fazla 15 saniyede bir, diğer değişiklikler anında kaydedilir. Sayfa değiştirince bekleyenler de yazılır. Kenar çubuğundaki "Şimdi kaydet" düğmesi de vardır.

## Çevrimdışı sürüm (`docs/` klasörü)

İnternet olmadan çalışan, telefona yüklenebilir ayrı bir sürümdür. İçinde Elif-Ba Kitabı (sayfa sayfa), 10 Günde Kur'an planı, Elifba Yolu (18 aşama, birleştirme ve okuma alıştırmaları dahil), Esma-ül Hüsna, zikirmatik, günlük dualar Namaz Tesbihatı, Kıssalar ve Hikâyeler, Kur'an'ı Anlıyorum (30 cüz) ve Umre (şavt şavt tavaf ve sa'y, hazırlık listesi) vardır. Kur'an cüzleri, namaz vakitleri ve imam sesleri internet gerektirdiği için yalnızca Streamlit sürümündedir.

GitHub Pages'i açmak için: depoda **Settings → Pages → Build and deployment → Source: Deploy from a branch → Branch: `main`, klasör: `/docs`** seçip Save'e basın. Adres `https://<kullanıcı>.github.io/kuran/` olur.

Telefonda bu adresi bir kez internetle açın, sonra tarayıcı menüsünden "Ana ekrana ekle" / "Uygulamayı yükle" deyin. Bundan sonra internetsiz de açılır. İlerleme yalnızca o cihazda saklanır. `docs/data.js` dosyası `app.py` içindeki verilerden üretilmiştir.

Sûreleri internetsiz kullanmak için uygulamada İndirilenler kartına girip sûreyi seçin ve bir kez **İndir**'e basın (Wi-Fi önerilir). Metin, meal ve ses telefonun kendi depolamasına kaydedilir. Tarayıcı verisini temizlerseniz yeniden indirmeniz gerekir.
