# Muse-Godot Bridge

ربط وكيل ذكاء اصطناعي (Muse) بمحرر Godot 4 على الهاتف، ليعدل مشروعك
مباشرة وأنت ترى العقد تظهر في المحرر، وكل تعديل قابل للتراجع بـ Ctrl+Z.

Connect an AI agent (Muse) to the Godot 4 editor on your phone, so the
agent edits your project live while you watch nodes appear in the editor.
Every edit is undoable with Ctrl+Z.

## المعمارية / Architecture

```
Agent (Muse) --direct: localhost / LAN / temporary tunnel + token-->
  agent queue (persistent) --> Python bridge server (Termux, persistent queue)
                                                    |  WebSocket, localhost + token
                                                    v
                                          Godot editor plugin (GDScript, auto-reconnect)
                                                    |
                                                    v
                                          Open scene (undoable edits)
```

- `addons/muse_godot_bridge/` — إضافة محرر GDScript خالصة، لا .NET ولا حزم مدفوعة.
  Pure GDScript editor plugin. No .NET, no paid packages.
- `server/bridge_server.py` — خادم بايثون بمكتبة قياسية فقط، صفر اعتمادات.
  Python server, standard library only, zero dependencies.
- `server/mcp_server.py` — غلاف MCP لأي عميل MCP. MCP stdio wrapper.
- `server/agent_client.py` — عميل الوكيل مع قائمة انتظار دائمة عنده.
  Agent-side client with its own persistent command queue.

## لماذا بايثون لا Node؟ / Why Python, not Node?

قرار مقصود: الوكلاء يتفوقون في كتابة بايثون وتصحيحها، وعلى الهاتف في
Termux بايثون تثبيت واحد `pkg install python` بلا `npm install` وبلا
`node_modules` وبلا بناء حزم أصلية قد يفشل على أندرويد. الخادم كله ملف
واحد بمكتبة قياسية، يعمل كما هو.

Deliberate choice: AI agents write and debug Python far more reliably
than Node, and on a phone in Termux Python is a single
`pkg install python` — no `npm install`, no `node_modules`, no native
builds that can fail on Android. The whole server is one stdlib file.

## التوصيل المباشر والمزامنة عند الانقطاع / Direct connection & offline sync

الوكيل يتصل مباشرة بخادم الهاتف أثناء جلسة العمل، والرمز مطلوب دائماً.
القناة واحدة من ثلاث، بترتيب الأفضلية:

1. **نفق مؤقت** تشغله وقت الجلسة وتغلقه بعدها (الأسهل عن بعد):
   في Termux بجانب الخادم شغّل نفقاً مثل
   `cloudflared tunnel --url http://127.0.0.1:8765`
   فيعطيك رابطاً مؤقتاً؛ ضعه عند الوكيل في `BRIDGE_URL` مع الرمز نفسه.
   أغلق النفق عند انتهاء الجلسة، فلا يبقى باب مفتوحاً أبداً.
2. **نفس شبكة الواي فاي**: `BRIDGE_HOST=0.0.0.0` والوكيل يتصل بعنوان
   الهاتف على الشبكة المحلية. للشبكة الموثوقة فقط، والرمز يبقى مطلوباً.
3. **محلياً** على الجهاز نفسه: `127.0.0.1` كما هو افتراضياً.

من يملك الرابط والرمز يتحكم في محررك، فعاملهما ككلمة سر: لا تنشرهما،
وأغلق النفق بعد الجلسة.

### إن انقطع الاتصال

- الوكيل يواصل العمل في بيئته: كل أمر معدِّل يكتب أولاً في قائمة انتظار
  دائمة عند الوكيل (`agent_client.py`) بمعرف فريد، ثم يرسل بالترتيب.
- الخادم على الهاتف له قائمة انتظار دائمة أيضاً: إن كانت الإضافة غير
  متصلة قبل الأوامر ورتبها، وعند عودة الإضافة طبّقها بالترتيب.
- الإضافة تعيد الاتصال تلقائياً بتراجع تدريجي، ولوحتها تظهر الحالة:
  متصل، أو تتم المزامنة مع عدد المنتظر، أو منقطع مع عدد المنتظر.
- كل أمر يقرّ باستلامه وتطبيقه، ولا يطبق مرتين أبداً: المعرف الفريد
  يفحص عند الخادم وعند الإضافة، فإعادة الإرسال بعد ضياع الإقرار آمنة.
- قاعدة التعارض بسيطة وموثقة: التطبيق بترتيب القائمة، وللخصائص آخر
  كتابة تفوز، والإضافة والحذف آمنان عند التكرار بمعرفات لا تتكرر.
- الأدوات القارئة فقط (الشجرة، خاصية، لقطة) لا تنتظر: تحتاج المحرر
  الحي وتفشل فوراً عند الانقطاع بدل إعطاء معلومة قديمة.

The agent connects directly to the phone server during the work session,
token always required: a temporary tunnel you start for the session and
close afterwards (preferred remotely), the same trusted Wi-Fi LAN, or
localhost. Whoever holds URL + token controls your editor — treat them
as a password and close the tunnel after the session. On disconnection
the agent keeps working: mutating commands persist in the agent queue
(agent_client.py) and in the server queue, each with a unique id, apply
in order on reconnect, are acknowledged, and are never applied twice
(dedupe on both server and plugin). Conflict rule: queue order, last
write wins for properties, idempotent add/delete. Read-only tools are
never queued.

## الأدوات / Tools

`ping` · `get_scene_tree` · `create_scene` · `open_scene` · `create_script` · `attach_script` · `add_node` · `delete_node` · `set_property` ·
`get_property` · `connect_signal` · `save_scene` · `run_scene` ·
`stop_scene` · `screenshot` (best effort)

قيم Vector2/Vector3/Color ترسل هكذا:
`{"$type": "Vector2", "x": 40, "y": 60}`

## الأمان / Security

- الربط على `127.0.0.1` افتراضياً، والخادم يرفض البدء دون `BRIDGE_TOKEN`.
- الرمز يولده المستخدم ويبقى عنده؛ الإضافة ترسله في ترويسة المصافحة.
- لا تعرض الخادم للإنترنت مباشرة أبداً. للوصول عن بعد استخدم نفقاً آمناً
  تتحكم فيه أنت، والرمز يبقى مطلوباً.

Binds to `127.0.0.1` by default and refuses to start without
`BRIDGE_TOKEN`. Never expose it to the internet directly; for remote
access use a secure tunnel you control, token still required.

## التثبيت على الهاتف / Phone install

الدليل الكامل خطوة خطوة: [docs/phone-install-ar.md](docs/phone-install-ar.md)

باختصار: شغل الخادم في Termux بالرمز، انسخ `addons/muse_godot_bridge`
إلى مشروعك، فعّل الإضافة من Project Settings ثم Plugins، الصق الرمز في
لوحة Muse Bridge واضغط Connect.

## الاختبار / Tests

```
GODOT_BIN=/path/to/godot node test/run-test.js
GODOT_BIN=/path/to/godot python3 test/run-sync-test.py
GODOT_BIN=/path/to/godot python3 test/run-create-scene-test.py
GODOT_BIN=/path/to/godot python3 test/run-script-test.py
```

الأول يشغل الخادم ومشروع Godot تجريبياً دون شاشة ويتحقق من الأدوات كلها.
الثاني يحاكي الانقطاعين الحقيقيين: أوامر تتراكم والإضافة غائبة ثم تطبق
بالترتيب مرة واحدة عند اتصالها، وإعادة إرسال معرف مطبق لا تكرر العقدة،
ثم الخادم نفسه يسقط فيواصل الوكيل في قائمته، وعند عودة الخادم تعيد
الإضافة الاتصال وحدها وتتم المزامنة.

## الحالة / Status

v0.2.0 — توصيل مباشر ومزامنة عند الانقطاع بقائمتي انتظار دائمتين وإقرار
لكل أمر وإعادة اتصال تلقائية. مختبر دون شاشة على Godot 4.7.2: اختبار
الأدوات واختبار الانقطاع والمزامنة كلاهما ناجح. الربط الحي عبر نفق على
هاتف حقيقي خطوة تحقق عند المستخدم.

v0.2.0 — direct connection + offline sync with persistent queues on both
sides, per-command acks, auto-reconnect. Headless Godot 4.7.2 tool and
sync tests pass. Live tunnel connection on a real phone is the user's
verification step.

## الرخصة / License

MIT — انظر [LICENSE](LICENSE).


v0.3.0 — أداتا `create_scene` و`open_scene`: الوكيل ينشئ مشهداً جديداً
بعقدة جذر يختار نوعها، يفتحه في المحرر ويحفظه في مسار `res://`، أو يفتح
مشهداً موجوداً بمساره، فلا يتعطل العمل عند «no scene open».

v0.3.0 — `create_scene` and `open_scene` tools: the agent creates a new
scene with a chosen root type, opens it in the editor and saves it to a
`res://` path, or opens an existing scene by path, so work no longer
stalls on "no scene open".

v0.4.0 — أداتا `create_script` و`attach_script`: الوكيل يكتب ملف
GDScript داخل المشروع (`res://....gd` فقط) ويعيد تحميله في المحرر،
ويرفقه بعقدة في المشهد المفتوح عبر نظام التراجع، فصارت الحركة والقفز
ممكنين من الوكيل مباشرة. الأداتان ضمن أوامر المزامنة عند الانقطاع.

v0.4.0 — `create_script` and `attach_script` tools: the agent writes a
GDScript file inside the project (`res://....gd` only), reloads it in
the editor, and attaches it to a node in the open scene through the
undo system, so movement and jumping are now agent-buildable. Both
tools are mutating sync commands.

## Muse Floating Assistant (unofficial) — v0.5.0

تطبيق أندرويد غير رسمي من KG Solutions، ليس من Meta ولا يمثلها،
ولا يستخدم شعارها. دائرة تميمة أصلية عائمة فوق محرر Godot تفتح لوحة
محادثة عربية قابلة للتصغير والتكبير بالسحب والطي إلى الدائرة، لمراسلة
الوكيل عبر قناة محادثة خادم الجسر دون واتساب أو تطبيق Muse في
الذاكرة. إرسال عدة رسائل متتالية دون انتظار الرد، زر إيقاف يلغي الرد
المنتظر، وإرسال صور من المعرض.

الاقتران ديناميكي: الإعداد اليدوي مرة واحدة فقط (إذن الظهور فوق
التطبيقات). الخادم يطبع عند بدئه كود اقتران جلسة قصيراً ورابطاً عميقاً
`musefloating://pair?server=...&code=...`، التطبيق يلتقط الكود أو
الرابط فيتصل وحده ويحفظ الخادم والرمز، وعند بدء جلسة جديدة يعيد
الاتصال تلقائياً بآخر خادم معروف ويتحقق من صحته. الكود لمرة واحدة
وينتهي بعد 10 دقائق، فعامله كالرمز ولا تشاركه.

الوكيل لا يستقبل الأحداث إلا عبر قنواته، فيترقب رسائل القناة دورياً
أثناء جلسة يطلبها المستخدم (`/chat/watch`) ويرد فيها.

Muse Floating Assistant (unofficial) is an unofficial Android app by
KG Solutions, not from or endorsed by Meta, with an original diamond
mascot. A floating bubble over the Godot editor opens a resizable
Arabic chat panel talking to the bridge server chat channel: send
several messages without waiting, stop a pending reply, send images.
Dynamic pairing: one-time setup only (overlay permission); the server
prints a short one-time session code and a `musefloating://pair`
deep link, the app redeems it, connects by itself, and later
reconnects automatically to the last known server. The agent polls
the channel during a watch session the user starts.

APK: GitHub Releases, tag `floating-v*`. Debug-signed on purpose: this
repo is public and holds no private key, so a future update may need
uninstalling the old build first if the signature changes.

## صلاحيات شاملة / Full powers — v0.5.0

حتى لا نحتاج تحديث الإضافة عند كل قدرة جديدة:

- `eval_gdscript`: تنفيذ GDScript عام في المحرر بنتيجة مرجعة
  (متغيرات: `core`, `root`, `editor`).
- ملفات المشروع: `read_file` / `write_file` / `list_dir` /
  `delete_file` / `move_file` داخل `res://` فقط، أنواع نصية آمنة،
  وحذف أو نقل `project.godot` مرفوض.
- إعدادات المشروع وخريطة الإدخال: `get_project_setting` /
  `set_project_setting` / `list_input_actions` / `add_input_action`.
- `download_asset`: تنزيل أصل أو بلجن من رابط ويب إلى داخل `res://`
  مباشرة (`url` و`path`، و`unzip=true` لفك ZIP داخل المشروع مع حماية
  zip-slip، حد 64MB، إعادة توجيه مدعومة). هكذا يضيف الوكيل أصولاً
  جاهزة وإضافات Godot من الويب دون تنزيل يدوي.
- سجل Output: كل أداة تنفذ تكتب سطراً `[Muse Bridge] ▶/✓/✗ ...`
  في قسم المخرجات، والتنزيل يعرض تقدمه دورياً (نسبة وبايتات) من
  الإضافة نفسها.
- مراسلة داخل المحرر (بديل كامل عن التطبيق العائم): رفع صور من
  المحرر (png/jpg/webp بنفس صيغة image_base64)، ومؤشر نشاط حي
  (يترقب/يعمل الآن: ينفذ أداة كذا/خامل) بنبض بصري، يتغذى من حالة
  الخادم وأحداث الأدوات.
- التقاط أخطاء تلقائي: Logger عبر OS.add_logger يلتقط أخطاء المحرر
  واللعبة، يعرضها في اللوحة والمخرجات، ويرسلها للوكيل عبر قناة
  المحادثة بلا نسخ من المستخدم، مع dedupe وحد 10 في الدقيقة.
- مراسلة داخل المحرر: dock الإضافة فيه قائمة رسائل وحقل كتابة وزر
  إرسال وزر إيقاف وحالة اتصال، على نقاط `/chat/*` نفسها وبالتوكن
  نفسه، فلا حاجة لتطبيق عائم أثناء العمل في Godot.
- `get_editor_log`: ذيل سجل المحرر إن وجد ملفه، و`screenshot`
  بأفضل جهد مع أبعاد الصورة.

**أمان صريح: الرمز يساوي تحكماً كاملاً في المحرر والمشروع**، لأن
`eval_gdscript` تنفيذ كود عام بتصميمه. لا تشارك الرمز ولا رابط
الاقتران أبداً، وأبق الخادم محلياً أو على شبكتك الخاصة (Tailscale)
أو نفق جلسة تغلقه بعدها.

Full powers so new capabilities need no plugin update: `eval_gdscript`
(arbitrary GDScript in the editor with a returned value), project
file tools inside `res://` only, project settings and input-map
tools, editor-log tail, best-effort screenshot, and `download_asset` (fetch an asset/plugin URL into `res://`, optional zip extraction with zip-slip guard, 64 MB cap). **Security: the token
equals full control** because eval is arbitrary code by design. Never
share the token or pairing link.
