# Muse-Godot Bridge

ربط وكيل ذكاء اصطناعي (Muse) بمحرر Godot 4 على الهاتف، ليعدل مشروعك
مباشرة وأنت ترى العقد تظهر في المحرر، وكل تعديل قابل للتراجع بـ Ctrl+Z.

Connect an AI agent (Muse) to the Godot 4 editor on your phone, so the
agent edits your project live while you watch nodes appear in the editor.
Every edit is undoable with Ctrl+Z.

## المعمارية / Architecture

```
Agent (Muse) --MCP stdio or HTTP JSON-RPC--> Python bridge server (Termux)
                                                    |  WebSocket, localhost + token
                                                    v
                                          Godot editor plugin (GDScript)
                                                    |
                                                    v
                                          Open scene (undoable edits)
```

- `addons/muse_godot_bridge/` — إضافة محرر GDScript خالصة، لا .NET ولا حزم مدفوعة.
  Pure GDScript editor plugin. No .NET, no paid packages.
- `server/bridge_server.py` — خادم بايثون بمكتبة قياسية فقط، صفر اعتمادات.
  Python server, standard library only, zero dependencies.
- `server/mcp_server.py` — غلاف MCP لأي عميل MCP. MCP stdio wrapper.

## لماذا بايثون لا Node؟ / Why Python, not Node?

قرار مقصود: الوكلاء يتفوقون في كتابة بايثون وتصحيحها، وعلى الهاتف في
Termux بايثون تثبيت واحد `pkg install python` بلا `npm install` وبلا
`node_modules` وبلا بناء حزم أصلية قد يفشل على أندرويد. الخادم كله ملف
واحد بمكتبة قياسية، يعمل كما هو.

Deliberate choice: AI agents write and debug Python far more reliably
than Node, and on a phone in Termux Python is a single
`pkg install python` — no `npm install`, no `node_modules`, no native
builds that can fail on Android. The whole server is one stdlib file.

## الأدوات / Tools

`ping` · `get_scene_tree` · `add_node` · `delete_node` · `set_property` ·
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
```

يشغل الخادم ومشروع Godot تجريبياً دون شاشة ويتحقق من: الاتصال، رفض رمز
خاطئ، قراءة الشجرة، إضافة عقدة، تعديل خاصية، ربط إشارة، حفظ المشهد
والتحقق من محتوى ملف `.tscn`، وحذف عقدة.

## الحالة / Status

v0.1.0 — مختبر دون شاشة على Godot 4.7.2 (الخادم والإضافة والأدوات)،
وتحميل الإضافة داخل المحرر متحقق منه. الربط الحي على هاتف حقيقي خطوة
تحقق عند المستخدم.

Tested headlessly on Godot 4.7.2; plugin loading inside the editor
verified. Live connection on a real phone is the user's verification step.

## الرخصة / License

MIT — انظر [LICENSE](LICENSE).
