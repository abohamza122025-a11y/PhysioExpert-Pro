# ملاحظات النشر والإعداد (Staging أولاً)

## قبل أول Deploy
1. **قاعدة البيانات:** هيتضاف جدول `webhook_event` وعمود `storage_key` في جدولي الصور تلقائيًا عند التشغيل (`db.create_all()` + `ensure_columns()`). مفيش حذف ولا تعديل لبيانات موجودة. خد backup قبل أول تشغيل على Production.
2. **المكتبات:** `requirements.txt` اتضاف له `Flask-Limiter` و`requests` و`Pillow` بنسخ مثبتة. شغّل `pip install -r requirements.txt`. للاختبارات: `requirements-dev.txt`. لو هتستخدم S3/R2: `requirements-storage.txt`.
3. **الريبو:** اتشال `physio.db` من التتبع وأُضيف `.gitignore`. الملف لسه موجود في **تاريخ** git القديم؛ لو كان فيه بيانات حقيقية فغيّر كلمات سر أي حساب كان فيه، أو امسح التاريخ (`git filter-repo`) لو الريبو عام.
4. **الاستيراد:** `scripts/clinical_import_mode.txt` رجع `DRY_RUN`. غيّره لـ `APPLY` بس لما تراجع نتيجة المعاينة.

## متغيرات البيئة الجديدة (Render)
| المتغير | الغرض |
|---|---|
| `SITE_URL` | **مطلوب على Render** لروابط استعادة كلمة السر ولروابط Paymob (`notification_url`/`redirection_url`) (مثال `https://physioexpertpro.onrender.com`). من غيره الدفع واستعادة كلمة السر بيرفضوا بدل ما يثقوا في Host header |
| `MAIL_SERVER`, `MAIL_PORT`, `MAIL_USE_TLS`, `MAIL_USERNAME`, `MAIL_PASSWORD`, `MAIL_DEFAULT_SENDER` | إرسال الإيميل. من غيرهم صفحة "نسيت كلمة السر" بترجع لرسالة التواصل مع الدعم زي ما كانت |
| `BREVO_API_KEY` | **الأفضل على Render المجاني**: إرسال الإيميل عبر Brevo API (HTTPS) لأن Render بيمنع منافذ SMTP على الخطة المجانية. لو موجود بيُستخدم بدل SMTP، وبيحتاج بس `MAIL_DEFAULT_SENDER` (لازم يكون مرسِل مؤكَّد في Brevo ← Senders). الخطة المجانية 300 رسالة/يوم |
| `ADMIN_ALERT_EMAIL` | إيميل إنذارات الدفع (الافتراضي `ADMIN_EMAIL`). الإنذارات بتتسجّل في اللوج دايمًا |
| `RATELIMIT_STORAGE_URI` | اختياري. من غيره العدّاد في ذاكرة كل worker (الـ Procfile الحالي worker واحد فمفيش مشكلة)؛ لو زوّدت الـ workers استخدم Redis (`redis://...`) |
| `TRUST_PROXY` | `1` لو مش على Render وفي reverse proxy واحد قدام التطبيق. ماتفعّلهاش من غير proxy (هتسمح بتزوير `X-Forwarded-For`) |
| `IMAGE_STORAGE` | `db` (الافتراضي) أو `s3` |
| `S3_BUCKET`, `S3_ENDPOINT_URL`, `S3_REGION`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | لو `IMAGE_STORAGE=s3` (مع Cloudflare R2 لازم `S3_ENDPOINT_URL`) |

## ⚠️ هتلاحظه بعد أول Deploy
- **كل المستخدمين المسجّلين هيتطلب منهم تسجيل دخول مرة تانية** (الجلسة بقت مربوطة ببصمة كلمة السر، عشان تغيير كلمة السر يطرد أي جلسة قديمة).
- `README_AR.md` و`apply_update.py` بيتكلموا عن نسخ `app.py` من حزمة تحديث: بعد التقسيم `app.py` لوحده مش كفاية (محتاج `core.py` و`models.py` وباقي الوحدات). انسخ الفولدر كله.

## ما اتغيّر
- **استعادة كلمة السر:** رابط موقّع صالح ساعة ولمرة واحدة، ومبيكشفش إذا كان الإيميل مسجّل.
- **حماية الدفع:** كل webhook بيتسجّل في `webhook_event`. حالات (مبلغ مختلف، مرجع غير معروف، refund، خصم مرتين، رقم عملية مستخدم قبل كده، أوردر مش بتاع الطلب، فشل التطبيق) بتظهر في `/admin/payments` وبتتبعت إنذار. لو التطبيق فشل بيرجّع 500 فـ Paymob يعيد المحاولة.
- **ربط الـ webhook بالطلب:** حقل `merchant_order_id` مش جزء من التوقيع (HMAC) عند Paymob، فبنخزّن رقم الأوردر (`order.id` الموقّع) على كل Payment ونرفض أي webhook رقم الأوردر فيه مختلف. رقم الأوردر بيتاخد من رد Paymob وقت فتح الدفع (`intention_order_id`)؛ **لازم تتأكد في أول عملية دفع تجريبية** إن عمود `provider_order_id` اتملى. لو Paymob ماردّش بيه، الحماية بترجع للتسجيل من أول webhook صالح (أضعف) والتنبيهات بتفضل شغالة.
- **Rate limiting:** الدخول 5/دقيقة و30/ساعة، التسجيل 10/ساعة، استعادة كلمة السر 5/ساعة لكل IP.
- **تقسيم `app.py`:** بقى نقطة دخول (`gunicorn app:app` شغّال كما هو) والكود في `core, models, auth, payments, images, ai, search, excel_io, ...`. أسماء الـ endpoints والروابط ما اتغيّرتش.
- **الاختبارات:** `pip install -r requirements-dev.txt && pytest`.

## نقل الصور إلى S3 (اختياري، تدريجي)
1. اضبط المتغيرات و`IMAGE_STORAGE=s3`: الصور **الجديدة** بتروح للـ bucket، والقديمة بتفضل بتتعرض من القاعدة.
2. **ماترجعش لـ `IMAGE_STORAGE=db` بعد ما تبدأ تستخدم S3**: الصور المرفوعة هتفضل تتعرض بس مش هيتمسح ملفها عند الحذف.
3. `python scripts/migrate_images_to_storage.py` (معاينة) ثم `--apply` (القاعدة بتحتفظ بنسخة).
4. بعد التأكد: `--apply --clear-db` لتفريغ النسخ من القاعدة.

## النسخ الاحتياطي
- **تحقق بنفسك من لوحة Render** إن قاعدة Production على خطة بتعمل backups (وإن مش على خطة مجانية بتنتهي). أنا ماقدرتش أشوف إعدادات حسابك.
- نسخة إضافية تحت سيطرتك: `scripts/backup_db.py` (محتاج `pg_dump`) بيرفع نسخة مضغوطة لـ bucket **خاص** ويمسح الأقدم من 30 يوم. شغّله كـ Cron Job على Render يوميًا. **ماترفعش النسخ على GitHub.**
- جرّب الاستعادة مرة على قاعدة تجريبية: نسخة ماتجرّبتش = نسخة مش مضمونة.

## لسه مفتوح (مش اتعمل)
- CSP لسه فيها `unsafe-inline` (محتاجة nonce في كل القوالب).
- ما فحصتش القوالب (XSS) ولا فحص ملكية البيانات في كل route ولا منطق Gemini.
- S3 وSMTP وPaymob ماتجرّبوش فعليًا (مفيش اتصال بيهم من بيئتي)؛ الاختبارات بتستخدم بدائل وهمية.

## النسخ الاحتياطي اليومي (GitHub Actions → Cloudflare R2)
1. **R2:** اعمل Bucket **خاص** (مثلًا `physio-backups`) + API Token بصلاحية Object Read & Write على الـ Bucket ده بس. خد Account ID وAccess Key ID وSecret.
2. **GitHub → Settings → Secrets and variables → Actions → New repository secret**، أضف: `DATABASE_URL` (الرابط **الخارجي** لقاعدة الإنتاج)، `S3_BUCKET`، `S3_ENDPOINT_URL` (`https://<ACCOUNT_ID>.r2.cloudflarestorage.com`)، `AWS_ACCESS_KEY_ID`، `AWS_SECRET_ACCESS_KEY`.
3. **GitHub → Settings → Branches → Default branch:** خلّيه `feature/exercise-images-staging` (أو ادمج الملف في `main`). من غير كده الجدولة والزر اليدوي مش هيشتغلوا.
4. **Actions → Daily database backup → Run workflow** مرة للتجربة، وتأكد إن ملف `.sql.gz` ظهر في الـ Bucket.
5. **جرّب الاستعادة** مرة على قاعدة تجريبية: `gunzip -c physio-....sql.gz | psql "<رابط قاعدة فاضية>"`.
- الريبو عام: **ماتستخدمش** artifacts ولا ترفع النسخ لـ GitHub. بيانات العملاء بتروح للـ Bucket الخاص بس.
- GitHub بيوقف الجداول الزمنية لو الريبو ما فيهوش نشاط 60 يوم: شغّل الـ workflow يدويًا كل فترة.

## نشاط المستخدمين وإدارة الأدمنز
- لوحة الأدمن > User Activity: مين دخل، آخر نشاط، عدد الزيارات والوقت (تقريبي)، البحث (ونتيجته)، والطباعة. الضغط على الإيميل يفتح التفاصيل.
- Manage Admins (للأدمن الرئيسي بس = إيميل `ADMIN_EMAIL`): إضافة/سحب أدمن بإيميل مستخدم مسجّل + تأكيد بكلمة سرك.
- النسخة الكاملة (Export) والاستعادة (Restore) بقت للأدمن الرئيسي بس.
- التتبّع بيبدأ من لحظة النشر؛ راجع صفحة الخصوصية.

## مراجعة الأمان (ديسمبر)
- CSP: السكريبتات بقت بـ nonce لكل طلب بدون `unsafe-inline`، ومفيش inline handlers (`script-src-attr 'none'`)، والمصادر الخارجية محدودة بـ jsdelivr و cdnjs و Google Fonts. الأنماط (style) لسه `unsafe-inline`.
- التسجيل بيقبل إيميل بصيغة عادية فقط (قبل كده كان أي نص فيه @ بيعدّي).
- اختبارات: كل مسارات /admin مقفولة لغير الأدمن، والـ HTML في حقول البروتوكول بيتعمله escape.
- لو ظهر عنصر مش شغّال بعد النشر، افتح Console في المتصفح وابعت أي رسالة "Content Security Policy".
