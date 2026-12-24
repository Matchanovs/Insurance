# ClaimsOS'ni serverga o'rnatish

Bir marta bajariladi, taxminan 1–2 soat. Dasturchi bo'lish shart emas: buyruqlarni navbat bilan nusxalab qo'ying.
`claims.example.uz` o'rniga har doim o'z manzilingizni yozing.

## 1. Server (VPS) olish

O'zbekistondagi provayderdan VPS ijaraga oling. Mijozlarning shaxsiy ma'lumotlari saqlanadi, shuning uchun server
O'zbekistonda bo'lishi kerakligini yuristingiz bilan tasdiqlang.

- Ubuntu 24.04 (64-bit)
- 4 yadro, 8 GB xotira (eng kami 2 yadro, 4 GB), 100 GB SSD
- Statik IP manzil. 80 va 443-portlar internetga ochiq bo'lsin.

Provayder sizga IP manzil va kirish ma'lumotini beradi.

## 2. Domenni ulash

Domen sozlamalarida **A** yozuv yarating: nomi `claims`, qiymati serverning IP manzili. Tekshirish: IP manzil chiqishi kerak.

```bash
nslookup claims.example.uz
```

## 3. Serverga kirish va Docker o'rnatish

```bash
ssh root@SERVER_IP
```

```bash
curl -fsSL https://get.docker.com | sh
```

Faqat kerakli portlarni oching:

```bash
ufw allow OpenSSH && ufw allow 80 && ufw allow 443 && ufw --force enable
```

## 4. Dasturni yuklash

Ombor yopiq bo'lsa, GitHub'da faqat o'qish huquqli «deploy key» yarating (repo → Settings → Deploy keys) va shu orqali yuklang.

```bash
git clone git@github.com:matchanovs/insurance.git /opt/claimsos
```

```bash
cd /opt/claimsos
```

## 5. Ishga tushirish

```bash
./scripts/deploy.sh claims.example.uz
```

Skript kuchli parollar bilan `.env` yaratadi, dasturni quradi, HTTPS sertifikatini oladi va hammasini ishga tushiradi.
Birinchi marta 10–20 daqiqa.

**Muhim:** `.env` faylining nusxasini darhol serverdan tashqarida, xavfsiz joyda (masalan, parol menejerida) saqlang.
Undagi `FIELD_ENCRYPTION_KEY` yo'qolsa, JSHSHIR va pasport raqamlari o'qilmay qoladi. `BACKUP_PASSPHRASE` yo'qolsa,
zaxira nusxalar ochilmaydi. Bu fayl va zaxira nusxalarni bitta joyda saqlamang.

```bash
cat .env
```

## 6. Birinchi administrator

```bash
docker compose -f compose.prod.yaml exec web python manage.py bootstrap_tenant
```

`https://claims.example.uz` ni oching va kiring. Administrator birinchi kirishda telefondagi Google Authenticator
(yoki shunga o'xshash) ilovani ulaydi. Keyin **Sozlamalar** bo'limida: kompaniya ma'lumotlari, qo'mita, bayonnoma
shabloni, pochta qutisi, Telegram bot. **Foydalanuvchilar** bo'limida xodimlarni qo'shing.

## 7. O'rnatilganini tekshirish

- [ ] Sayt `https://` bilan ochiladi va brauzer ogohlantirmaydi.
- [ ] Serverni qayta yuklang (`reboot`). 3 daqiqadan keyin sayt o'zi ishlaydi.
- [ ] Zaxira nusxa olinadi va boshqa serverda tiklanadi (8-bo'lim).

Hamma xizmatlar holati (`healthy` bo'lishi kerak; `backup` birinchi tungi nusxagacha `starting` turadi):

```bash
docker compose -f compose.prod.yaml ps
```

Sayt o'chib qolsa xabar olish uchun UptimeRobot kabi xizmatda `https://claims.example.uz/healthz` manzilini
5 daqiqalik tekshiruvga qo'ying. Bu sahifada hech qanday ma'lumot yo'q, faqat `ok` so'zi.

## 8. Zaxira nusxalar

Har kecha 02:30 da baza va barcha hujjatlar shifrlanib `backups/` papkasiga yoziladi. Oxirgi 14 kun va har oyning
birinchi nusxasi (bir yil) saqlanadi. **Nusxalarni boshqa joyga ham ko'chirib turing**: server yo'qolsa, ular ham yo'qoladi.
O'z kompyuteringizda:

```bash
scp root@SERVER_IP:/opt/claimsos/backups/claimsos-*.tar.gpg .
```

Hozir nusxa olish:

```bash
docker compose -f compose.prod.yaml run --rm backup sh /app/docker/backup.sh once
```

Tiklash (yangi serverda: 3–4-bosqichlar, keyin eski `.env` va nusxa faylini `/opt/claimsos` ga qo'ying).
**Diqqat:** shu serverdagi hozirgi ma'lumotlar o'chadi.

```bash
./scripts/restore.sh backups/claimsos-20260401-023000.tar.gpg
```

Uch oyda bir marta tiklashni sinov serverida mashq qiling.

## 9. Yangilash

Skript avval zaxira oladi, keyin yangilaydi.

```bash
cd /opt/claimsos && git pull && ./scripts/deploy.sh
```

## 10. Xavfsizlik ro'yxati

| Talab | Holati |
| --- | --- |
| `DEBUG=0`, kuchli tasodifiy kalitlar | `make_env.py` o'zi qo'yadi |
| Faqat HTTPS, xavfsiz cookie, HSTS | yoqilgan |
| Administrator uchun ikki bosqichli kirish | majburiy (`REQUIRE_ADMIN_2FA=1`) |
| 30 daqiqa harakatsizlikdan keyin chiqish | `SESSION_MINUTES=30` |
| Hujjatlar faqat qisqa muddatli imzolangan havola bilan | yoqilgan |
| Baza va Redis internetga ochiq emas | faqat 80 va 443 ochiq |
| JSHSHIR, pasport, parol va tokenlar bazada shifrlangan | yoqilgan |
| Zaxira nusxalar shifrlangan | AES-256 |
| Serverga parol bilan emas, SSH kalit bilan kirish | **o'zingiz sozlang** |
| Ubuntu xavfsizlik yangilanishlari (`apt upgrade`) | **oyiga bir marta** |

## Muammo bo'lsa

| Belgi | Nima qilish |
| --- | --- |
| Sertifikat olinmadi | 2-bosqichdagi domen IP manzili to'g'rimi, 80 va 443 ochiqmi? `docker compose -f compose.prod.yaml logs caddy` |
| Sahifa ochilmaydi | `docker compose -f compose.prod.yaml logs --tail 50 web` |
| Xatlar kelmayapti | Sozlamalar → Pochta qutilari → «Ulanishni tekshirish» |
| Bot javob bermayapti | Sozlamalar → Telegram bot, keyin `logs bot` |
| Parol unutildi | Boshqa administrator Foydalanuvchilar bo'limida almashtiradi |

## Onlayn sinov (demo)

Faqat o'ylab topilgan ma'lumotlar uchun. Haqiqiy da'volar uchun ishlatmang: zaxira nusxa yo'q, baza ham shu konteyner ichida.

- Image `DEMO=1` build argumenti bilan yig'iladi, ishga tushirish buyrug'i: `bash /app/docker/demo.sh`.
- Kerakli o'zgaruvchilar: `DEMO=1`, `DEMO_PASSWORD` (hamma demo foydalanuvchilar uchun parol). Disk `/data` ga ulanadi.
- Railway'da qo'shimcha: `RAILWAY_RUN_UID=0` (disk root'ga tegishli; skript o'zi `app` foydalanuvchisiga o'tadi).
- Hech kim ishlatmasa konteyner uxlashi mumkin; keyingi ochilishda taxminan 15 soniyada uyg'onadi.
