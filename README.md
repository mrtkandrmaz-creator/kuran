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
