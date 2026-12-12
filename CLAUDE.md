# Proje notları

- İki sürüm var: çevrimiçi Streamlit uygulaması (`app.py`) ve çevrimdışı PWA (`docs/`).
- Kullanıcının kalıcı isteği: her değişiklik **iki sürüme de** uygulanır. Çevrimdışı sürümde karşılığı olmayan (internet gerektiren) özellikler hariç: Kur'an cüzleri, namaz vakitleri, imam sesleri.
- `docs/data.js` `app.py` verilerinden üretilir. Veri veya soru değişirse yeniden üretilmeli, `docs/sw.js` içindeki `CACHE` sürümü artırılmalı ki telefonlar yeni dosyaları alsın.
- Yanıtlar Türkçe. Değişiklikler `main`'e itilir, Streamlit kendiliğinden güncellenir.
