LAN Messenger Pro

پیام‌رسان امن، سبک و بدون سرور برای شبکه‌های محلی و VLAN.  
LAN Messenger Pro برای محیط‌هایی ساخته شده که می‌خواهند گفت‌وگو، اعلان گروهی و ارسال فایل داخل همان شبکه انجام شود، بدون حساب کاربری، بدون سرور مرکزی و بدون وابستگی به اینترنت.

برنامه همکاران را خودکار در LAN/VLAN پیدا می‌کند، ارتباط مستقیم peer-to-peer می‌سازد و ترافیک پیام و فایل را با TLS 1.3 و هویت دستگاه Ed25519 محافظت می‌کند.

خلاصهٔ سریع

مورد	مقدار
نام برنامه	LAN Messenger Pro
نسخه	2.0.0
پکیج Python	lanmessenger
فایل اجرا	LANMessengerPro.bat یا dist\LANMessengerPro.exe
نصب‌کننده	dist\LANMessengerProSetup.exe
مسیر دادهٔ کاربر	%APPDATA%\LANMessengerPro
پورت پیام‌رسان	TCP 45900
پورت کشف همکاران	UDP 45911
گروه multicast	239.255.77.77
پروتکل	v2، TLS-only، signed discovery
سیستم هدف	Windows 10 / 11

چرا بدون IP و بدون سرور کار می‌کند؟

LAN Messenger Pro دو کار را هم‌زمان انجام می‌دهد:

1. کشف خودکار همکاران  
   هر دستگاه حضور خودش را با بسته‌های UDP روی multicast آدرس 239.255.77.77 و broadcast شبکه (255.255.255.255) روی پورت 45911 اعلام می‌کند. این بسته‌ها امضا می‌شوند تا دستگاه ناشناس نتواند هویت جعلی بسازد.

2. ارتباط مستقیم با همکار  
   بعد از کشف، برنامه با TCP روی پورت 45900 مستقیم به دستگاه مقابل وصل می‌شود و ارتباط را با TLS 1.3 و هویت Ed25519 برقرار می‌کند.

بنابراین نه سرور لازم است، نه لیست IP، نه حساب کاربری. تا وقتی دستگاه‌ها در یک VLAN یا subnet باشند و multicast/broadcast بین آن‌ها عبور کند، یکدیگر را می‌بینند.

ویژگی‌ها

• کشف خودکار همکاران روی LAN/VLAN، بدون تنظیم دستی IP
• گفت‌وگوی دو نفره و ارسال به همه برای همکاران آنلاین همان کانال
• ارسال متن، فایل و پوشه
• Drag & Drop برای فایل و پوشه
• ارسال کل پوشه به‌صورت یک پیام واحد: نام پوشه، تعداد فایل، حجم کل و یک پذیرش/رد برای همهٔ فایل‌ها
• انتقال هم‌زمان: گیرنده می‌تواند هنگام آپلود شدن فایل روی فرستنده، همان لحظه دانلود را شروع کند
• ارسال بدون نگه‌داری کپی دائمی روی سیستم فرستنده
• صف آفلاین تا ۳ روز برای پیام‌هایی که گیرنده موقتاً در دسترس نیست
• وضعیت آنلاین، غایب، مشغول و نامرئی
• پیام وضعیت
• «در حال نوشتن…»
• تیک ارسال، تحویل و خوانده‌شدن
• ویرایش پیام متنی بعد از ارسال
• جست‌وجو در گفت‌وگوها و متن پیام‌ها
• اعلان دسکتاپ از سینی سیستم
• ۵ صدای اعلان قابل انتخاب
• رابط فارسی راست‌به‌چپ و انگلیسی
• پوستهٔ تیره و روشن
• اجرای خودکار با ویندوز
• پنجرهٔ مستقل مبتنی بر Microsoft Edge
• اجرا به‌صورت portable یا نصب همه‌کاربره
• فایروال برنامه‌محور: اجازه برای LANMessengerPro.exe، نه باز کردن دائمی یک پورت ثابت

امنیت در نسخهٔ 2

نسخهٔ 2 با نسخهٔ قدیمی plain-text سازگار نیست. این عمدی است.

هویت دستگاه

هر دستگاه در اولین اجرا یک هویت Ed25519 می‌سازد:

• کلید خصوصی دستگاه
• گواهی محلی برای TLS
• fingerprint قابل مقایسه
• device id پایدار

این اطلاعات در پوشهٔ کاربر ذخیره می‌شود:

%APPDATA%\LANMessengerPro\identity\

ارتباط امن

• ارتباط پیام و فایل فقط بعد از handshake امن برقرار می‌شود.
• حداقل نسخهٔ TLS، مقدار TLS 1.3 است.
• اعلان‌های discovery امضا می‌شوند.
• اثر انگشت دستگاه مقابل در سیستم Trust ذخیره می‌شود.
• اگر fingerprint دستگاهی تغییر کند، برنامه آن را به‌عنوان تغییر هویت تشخیص می‌دهد.

حالت‌های اعتماد

در تنظیمات امنیتی، حالت اعتماد دستگاه‌ها قابل تغییر است:

حالت	رفتار
prompt	پیش‌فرض؛ برای دستگاه جدید تأیید کاربر لازم است
strict	سخت‌گیرانه‌تر؛ دستگاه ناشناس یا تغییریافته پذیرفته نمی‌شود
auto	اعتماد آسان‌تر برای شبکه‌های کاملاً کنترل‌شده

پیشنهاد: برای محیط کاری واقعی، حالت prompt یا strict را نگه دارید.

پیش‌نیازها

مورد	حداقل
ویندوز	Windows 10 یا Windows 11
Python	فقط برای اجرای سورس یا ساخت خروجی، نسخهٔ 3.9+
Microsoft Edge	برای پنجرهٔ برنامه
اینترنت	فقط برای نصب dependencyها هنگام build
dependency زمان اجرا	cryptography برای TLS و Ed25519
ساخت EXE	PyInstaller

نسخهٔ EXE و نصب‌کنندهٔ ساخته‌شده روی سیستم مقصد به Python نیاز ندارند.

شروع سریع با نصب‌کننده

روش پیشنهادی برای نصب روی هر رایانه:

1. فایل LANMessengerProSetup.exe را روی رایانه کپی کنید.
2. دوبار کلیک کنید.
3. اگر UAC نمایش داده شد، Yes را بزنید.
4. چند ثانیه صبر کنید تا پیام نصب موفق نمایش داده شود.
5. از میان‌بر LAN Messenger Pro روی دسکتاپ یا Start Menu اجرا کنید.

نصب‌کننده این کارها را انجام می‌دهد:

• برنامه را در مسیر زیر نصب می‌کند:

C:\ProgramData\LANMessengerPro

• میان‌بر را برای همهٔ کاربران روی Desktop و Start Menu می‌سازد.
• قاعدهٔ فایروال برای خود LANMessengerPro.exe می‌سازد.
• میان‌برها و نصب قدیمی SoftRose را تا حد امکان پاک‌سازی می‌کند.
• پیام‌ها، تنظیمات و هویت دستگاه کاربر را حذف نمی‌کند.

حذف نصب:

LANMessengerProSetup.exe --uninstall

حذف نصب همراه با پاک کردن فایل‌های نصب‌شدهٔ برنامه:

LANMessengerProSetup.exe --uninstall

نکته: داده‌های کاربر در %APPDATA%\LANMessengerPro باقی می‌مانند.

اجرای بدون نصب

اگر نصب‌کننده ندارید یا می‌خواهید برنامه را portable اجرا کنید:

1. پوشهٔ پروژه یا خروجی build را روی رایانه کپی کنید.
2. یکی از این‌ها را اجرا کنید:

LANMessengerPro.bat

یا اگر خروجی build آماده است:

dist\LANMessengerPro.exe

3. اگر Windows Firewall پیام داد، برای شبکهٔ Private یا Domain گزینهٔ Allow access را بزنید.
4. برنامه باز می‌شود و همکاران هم‌شبکه بعد از چند ثانیه در فهرست ظاهر می‌شوند.

اگر همکاران دیده نمی‌شوند، بخش «عیب‌یابی شبکه» را ببینید.

نصب دستی برای کاربر فعلی

این روش Administrator نمی‌خواهد، مگر اینکه بخواهید rule فایروال بسازید.

در PowerShell داخل ریشهٔ پروژه:

powershell -ExecutionPolicy Bypass -File .\install.ps1

این دستور میان‌برهای کاربر فعلی را می‌سازد:

• Desktop
• Start Menu

گزینه‌ها:

# ساخت میان‌برها + اجرای خودکار هنگام ورود به ویندوز
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Autostart

# ساخت میان‌برها + تلاش برای ساخت rule فایروال
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Firewall

# حذف میان‌برها و autostart کاربر فعلی
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Uninstall

اگر -Firewall را بدون Administrator اجرا کنید، اسکریپت به شما می‌گوید که باید PowerShell را elevated باز کنید.

نصب همه‌کاربره با deploy.ps1

برای نصب روی یک سیستم برای همهٔ کاربران:

powershell -ExecutionPolicy Bypass -File .\deploy.ps1

این اسکریپت در صورت نیاز درخواست Administrator می‌دهد.

کارهایی که انجام می‌دهد:

• کپی LANMessengerPro.exe به:

C:\ProgramData\LANMessengerPro

• ساخت میان‌بر در Public Desktop
• ساخت میان‌بر در Start Menu همهٔ کاربران
• ساخت rule فایروال برای LANMessengerPro.exe
• حذف میان‌برها و نصب قدیمی SoftRose
• امکان ثبت autostart در HKLM

گزینه‌ها:

# پیش‌نمایش بدون اعمال تغییر
powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -DryRun

# نصب بدون تغییر فایروال
powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -NoFirewall

# نصب + اجرای خودکار برای همهٔ کاربران
powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -Autostart

# حذف نصب، بدون حذف داده‌های کاربر
powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -Uninstall

# حذف نصب + حذف فایل‌های نصب‌شدهٔ برنامه
powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -Uninstall -RemoveFiles

پیش از اجرای deploy.ps1 باید خروجی برنامه ساخته شده باشد:

dist\LANMessengerPro.exe

اگر هنوز ساخته نشده، اول build.bat را اجرا کنید.

ساخت محیط توسعه

در ریشهٔ پروژه:

setup.bat

این دستور:

• .venv را می‌سازد یا اگر خراب باشد ترمیم می‌کند.
• dependencyهای requirements.txt را نصب می‌کند.
• cryptography و pyinstaller را آماده می‌کند.

برای نصب ابزارهای توسعه و تست:

.venv\Scripts\python.exe -m pip install -r requirements-dev.txt

اجرای برنامه از سورس

بعد از setup.bat:

LANMessengerPro.bat

یا مستقیم:

.venv\Scripts\python.exe run.py

یا:

.venv\Scripts\python.exe -m lanmessenger

گزینه‌های خط فرمان:

--headless       اجرای هسته بدون باز کردن پنجره
--no-window      نام دیگر --headless
--minimized      شروع در سینی سیستم
--no-tray        بدون آیکون سینی سیستم
--port N         پورت local UI روی 127.0.0.1
--home DIR       مسیر دادهٔ کاربر
--version        نمایش نسخه

نمونه:

.venv\Scripts\python.exe run.py --minimized

ساخت فایل EXE

روی ویندوز:

setup.bat
build.bat

خروجی:

dist\LANMessengerPro.exe

این فایل تک‌فایل و windowed است، یعنی پنجرهٔ کنسول باز نمی‌کند.

اگر آیکون LANMessengerPro.ico در ریشه وجود داشته باشد، در خروجی استفاده می‌شود. اگر نبود، build بدون آیکون سفارشی انجام می‌شود.

ساخت نصب‌کنندهٔ یک‌فایلی

بعد از ساخت EXE:

build_setup.bat

خروجی:

dist\LANMessengerProSetup.exe

این فایل برای نصب روی سیستم‌های دیگر کافی است. روی سیستم مقصد به Python، سورس پروژه یا اینترنت نیاز نیست.

اجرای تست‌ها

نصب ابزارهای توسعه:

.venv\Scripts\python.exe -m pip install -r requirements-dev.txt

اجرای تست‌ها:

.venv\Scripts\pytest.exe

اجرای lint:

.venv\Scripts\ruff.exe check .

اجرای type check:

.venv\Scripts\mypy.exe lanmessenger

CI همین کارها را روی Windows و Ubuntu با Python 3.11 و 3.12 انجام می‌دهد.

استفاده از برنامه

گفت‌وگوی دو نفره

از فهرست سمت چپ روی نام همکار کلیک کنید و پیام بفرستید.

ارسال به همه

گفت‌وگوی ارسال به همه برای اعلان گروهی است. پیام یا فایل به همکاران آنلاین همان شبکه و همان کانال فرستاده می‌شود.

ارسال فایل

می‌توانید:

• روی دکمهٔ پیوست کلیک کنید.
• فایل را روی پنجره Drag & Drop کنید.

گیرنده می‌تواند فایل را بپذیرد یا رد کند. پیشرفت انتقال در هر دو سمت نمایش داده می‌شود.

ارسال پوشه

پوشه را روی پنجره رها کنید. برنامه آن را به‌صورت یک پیام واحد نمایش می‌دهد:

• نام پوشه
• تعداد فایل‌ها
• حجم کل
• یک دکمهٔ دریافت یا رد

ساختار داخلی پوشه هنگام دریافت حفظ می‌شود.

وضعیت

از کارت وضعیت خودتان می‌توانید حالت را تغییر دهید:

• آنلاین
• غایب
• مشغول
• نامرئی

حالت نامرئی باعث می‌شود در فهرست همکاران دیده نشوید.

جست‌وجو

کادر جست‌وجو هم نام همکاران را می‌گردد و هم متن پیام‌ها را.

میان‌برهای صفحه‌کلید

کلید	کار
/	رفتن به کادر جست‌وجو
Enter	ارسال پیام
Shift + Enter	خط جدید
Esc	بستن پنجره‌ها و پنل‌های باز

اعلان‌ها و سینی سیستم

وقتی پنجره را می‌بندید، برنامه لزوماً بسته نمی‌شود. اگر tray فعال باشد، برنامه کنار ساعت ویندوز ادامه می‌دهد.

رفتار tray:

• بستن پنجره: برنامه در tray می‌ماند.
• کلیک روی آیکون tray: پنجره باز می‌شود.
• راست‌کلیک روی آیکون tray: منوی Open و Exit
• پیام جدید وقتی پنجره بسته یا minimized است: اعلان ویندوز + صدای انتخابی
• خروج کامل: از منوی tray گزینهٔ Exit را بزنید.

برنامه صدای اعلان را خودش پخش می‌کند؛ notification ویندوز بدون صدای اضافی نمایش داده می‌شود تا صدای تکراری شنیده نشود.

تنظیمات شبکه

تنظیم	پیش‌فرض	توضیح
کانال	default	فقط دستگاه‌هایی که کانال یکسان دارند همدیگر را می‌بینند
پورت TCP	45900	پیام، فایل، رسیدها و وضعیت‌ها
پورت discovery	45911	UDP multicast/broadcast
multicast group	239.255.77.77	کشف خودکار همکاران
timeout حضور	۱۵ ثانیه	بعد از نبود اعلان حضور، همکار آفلاین فرض می‌شود
timeout typing	۴ ثانیه	مدت نمایش «در حال نوشتن…»

نکته: اگر پورت‌ها را تغییر می‌دهید، باید روی همهٔ دستگاه‌های همان گروه یکسان باشند.

نکته‌های مهم برای VLAN و Wi‑Fi

برای اینکه دستگاه‌ها یکدیگر را ببینند:

• باید در یک VLAN یا subnet باشند.
• اگر بین VLANها routing دارید، multicast/broadcast باید عبور کند.
• AP Isolation یا Client Isolation در Wi‑Fi باید خاموش باشد.
• اگر IGMP Snooping فعال است، multicast گروه 239.255.77.77 باید عبور کند.
• Windows Firewall باید LANMessengerPro.exe را مجاز کند.
• اگر شبکه روی پروفایل Public است، ویندوز سخت‌گیرتر عمل می‌کند. بهتر است شبکهٔ داخلی را Private یا Domain تنظیم کنید.
• VPN می‌تواند مسیر multicast/broadcast را مختل کند. برای تست، VPN را موقتاً خاموش کنید.
• اگر دستگاه چند کارت شبکه دارد، برنامه روی رابط‌های در دسترس اعلام حضور می‌کند.

محل نگه‌داری داده‌ها

داده‌های هر کاربر جداگانه ذخیره می‌شود:

%APPDATA%\LANMessengerPro\
├─ config.json              تنظیمات برنامه
├─ messages.db              تاریخچهٔ پیام‌ها، همکاران و trust records
├─ lanmessenger-pro.log     گزارش اجرا و خطاها
├─ instance.json            اطلاعات نسخهٔ در حال اجرا
├─ identity\                کلید و گواهی دستگاه
└─ browser\                 پروفایل اختصاصی Edge برای پنجرهٔ برنامه

فایل‌های دریافتی به‌صورت پیش‌فرض در این مسیر ذخیره می‌شوند:

%USERPROFILE%\Downloads\LAN Messenger Pro\

این مسیر از تنظیمات برنامه قابل تغییر است.

برای پشتیبان‌گیری از پیام‌ها و هویت دستگاه، پوشهٔ زیر را کپی کنید:

%APPDATA%\LANMessengerPro

اگر این پوشه حذف شود، دستگاه یک هویت جدید می‌سازد و همکاران قبلی آن را به‌عنوان دستگاه جدید یا changed تشخیص می‌دهند.

متغیرهای محیطی

مسیر داده

برنامه این متغیرها را به‌ترتیب بررسی می‌کند:

LMP_HOME
LANMESSENGERPRO_HOME
LANMSGR_HOME
SOFTROSE_HOME

دو مورد آخر فقط برای سازگاری با نسخه‌ها و اسکریپت‌های قدیمی نگه داشته شده‌اند.

نمونه:

set LMP_HOME=D:\LANMessengerProData
LANMessengerPro.bat

مسیر Microsoft Edge

اگر Edge در مسیر غیرمعمول نصب شده باشد، می‌توانید مسیر را دستی مشخص کنید:

LANMESSENGERPRO_EDGE
LMP_EDGE
SOFTROSE_EDGE

نمونه:

set LMP_EDGE=C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe
LANMessengerPro.bat

عیب‌یابی

همکاران دیده نمی‌شوند

• مطمئن شوید برنامه روی هر دو دستگاه اجراست.
• کانال شبکه در تنظیمات هر دو دستگاه یکسان باشد.
• هر دو دستگاه در یک VLAN یا subnet باشند.
• AP Isolation در Wi‑Fi خاموش باشد.
• VPN را موقتاً خاموش کنید.
• Windows Firewall باید LANMessengerPro.exe را مجاز کرده باشد.
• اگر از نصب portable استفاده می‌کنید، یک‌بار اجرا کنید:

powershell -ExecutionPolicy Bypass -File .\install.ps1 -Firewall

یا نصب همه‌کاربره:

powershell -ExecutionPolicy Bypass -File .\deploy.ps1

پیام ارسال می‌شود ولی تیک نمی‌خورد

• گیرنده ممکن است آفلاین باشد.
• پورت TCP 45900 ممکن است بسته باشد.
• اگر گیرنده در وضعیت نامرئی باشد، ممکن است در فهرست دیده نشود ولی پیام بعد از اتصال مستقیم تحویل شود.
• فایروال یا شبکه ممکن است TCP را اجازه بدهد ولی discovery را نه، یا برعکس.

فایل منتقل نمی‌شود

• محدودیت حجم فایل را در تنظیمات بررسی کنید.
• مقدار پیش‌فرض max_file_mb برابر ۲۰۴۸ مگابایت است.
• اگر فایل اجرایی یا خطرناک است، تنظیم block_executables می‌تواند جلوی باز شدن خودکار یا پذیرش ناامن را بگیرد.
• مسیر download باید قابل نوشتن باشد.

پنجره باز نمی‌شود

• شاید برنامه در tray کنار ساعت در حال اجراست؛ روی آیکون آن کلیک کنید.
• یک‌بار برنامه را از Task Manager ببندید و دوباره اجرا کنید.
• فایل log را بررسی کنید:

%APPDATA%\LANMessengerPro\lanmessenger-pro.log

• اگر Edge در مسیر غیرعادی نصب شده، LMP_EDGE را تنظیم کنید.

برنامه می‌گوید نسخهٔ دیگری در حال اجراست

برنامه برای هر کاربر فقط یک نمونه اجرا می‌کند. اگر نمونهٔ قبلی گیر کرده:

1. از Task Manager فرایند LANMessengerPro.exe را ببندید.
2. اگر لازم شد فایل زیر را پاک کنید:

%APPDATA%\LANMessengerPro\instance.json

3. دوباره برنامه را اجرا کنید.

پورت اشغال است

در تنظیمات شبکه، پورت TCP و discovery را تغییر دهید.  
همهٔ دستگاه‌های یک گروه باید همان مقادیر را داشته باشند.

محدودیت‌ها

• برنامه برای شبکهٔ محلی و VLAN طراحی شده، نه اینترنت عمومی.
• discovery به multicast/broadcast وابسته است؛ بعضی شبکه‌های سازمانی آن را محدود می‌کنند.
• ارسال پیام بین دو subnet فقط وقتی کار می‌کند که routing و firewall اجازه بدهند.
• برای ساخت EXE باید روی ویندوز build بگیرید.
• نصب‌کنندهٔ یک‌فایلی مخصوص ویندوز است.

ساختار پروژه

LANMessengerPro/
├─ lanmessenger/
│  ├─ api.py                 Local HTTP API and event stream
│  ├─ bus.py                 In-process event bus
│  ├─ config.py              Settings and filesystem paths
│  ├─ launcher.py            Desktop launcher, Edge window, tray lifecycle
│  ├─ service.py             App service: storage + network + transfers
│  ├─ store.py               SQLite storage
│  ├─ tray.py                Windows tray integration via ctypes
│  ├─ net/
│  │  ├─ core.py             TLS peer transport
│  │  ├─ discovery.py        Signed LAN discovery
│  │  ├─ identity.py         Ed25519 identity and TLS contexts
│  │  └─ proto.py            Framing and canonical JSON
│  └─ web/
│     ├─ index.html          Desktop UI shell
│     ├─ favicon.svg
│     ├─ css/app.css
│     ├─ js/app.js
│     ├─ js/i18n.js
│     └─ sounds/*.wav
├─ tests/
├─ run.py
├─ LANMessengerPro.bat
├─ setup.bat
├─ build.bat
├─ build_setup.bat
├─ install.ps1
├─ deploy.ps1
├─ installer.py
├─ requirements.txt
├─ requirements-dev.txt
└─ pyproject.toml

فایل‌های مهم

فایل	کاربرد
LANMessengerPro.bat	اجرای سریع برنامه از سورس یا .venv
setup.bat	ساخت/ترمیم .venv و نصب dependencyها
build.bat	ساخت dist\LANMessengerPro.exe
build_setup.bat	ساخت dist\LANMessengerProSetup.exe
install.ps1	نصب میان‌بر برای کاربر فعلی
deploy.ps1	نصب همه‌کاربره و فایروال
installer.py	wrapper نصب‌کنندهٔ یک‌فایلی
run.py	entry point سازگار با نام قدیمی و جدید پکیج
pyproject.toml	metadata، packaging و تنظیمات test/lint

توسعه و branchها

branch فعلی توسعهٔ نسخهٔ 2:

V2-infinall.ai

تا زمانی که build و تست کامل انجام نشده، این branch را مستقیم روی main merge نکنید.

پیشنهاد commitهای آخر:

refactor: rename package folder to lanmessenger
docs: update README for LAN Messenger Pro v2
test: update imports after package rename

مهاجرت از SoftRose

نسخهٔ 2 با نام جدید و مسیر دادهٔ جدید کار می‌کند:

%APPDATA%\LANMessengerPro

اسکریپت‌های نصب، میان‌برها و نصب قدیمی SoftRose را پاک‌سازی می‌کنند، اما داده‌های کاربر قدیمی را حذف نمی‌کنند.

اگر هنوز نسخهٔ قدیمی SoftRose روی سیستم اجراست، قبل از نصب نسخهٔ جدید آن را ببندید.

نام‌های قدیمی فقط به‌عنوان fallback موقت در بعضی اسکریپت‌ها و متغیرهای محیطی پشتیبانی می‌شوند تا مرحلهٔ migration بدون شکست انجام شود.

نکات فایروال

LAN Messenger Pro یک rule برنامه‌محور می‌سازد:

LAN Messenger Pro (Program)

این rule به فایل LANMessengerPro.exe وصل است، نه به شمارهٔ پورت. مزیتش این است که اگر بعداً پورت‌ها را در تنظیمات عوض کنید، لازم نیست rule جدید بسازید.

اگر فایل EXE را به مسیر دیگری منتقل کردید، rule فایروال را دوباره بسازید:

powershell -ExecutionPolicy Bypass -File .\install.ps1 -Firewall

یا برای نصب همه‌کاربره:

powershell -ExecutionPolicy Bypass -File .\deploy.ps1

مجوز

MIT License.
