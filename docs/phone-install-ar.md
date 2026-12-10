# دليل التثبيت على الهاتف خطوة خطوة

تحتاج: تطبيق Godot 4 على أندرويد، وتطبيق Termux فيه Python.

## 1. الخادم في Termux

```
pkg install python git
git clone <رابط المستودع> muse-godot-bridge
cd muse-godot-bridge/server
BRIDGE_TOKEN=ضع-رمزاً-سرياً-من-عندك python3 bridge_server.py
```

اختر رمزاً طويلاً عشوائياً واحتفظ به؛ ستلصقه في الإضافة وفي إعدادات
الوكيل. اترك جلسة Termux تعمل أثناء التحرير. عند نجاح البدء ترى:

```
[bridge] listening on http://127.0.0.1:8765 (plugin ws + agent /rpc)
```

## 2. الإضافة في مشروعك

1. انسخ مجلد `addons/muse_godot_bridge` إلى مجلد مشروعك، فيصبح المسار
   `addons/muse_godot_bridge/plugin.cfg` داخل المشروع.
2. افتح المشروع في Godot على الهاتف.
3. من Project ثم Project Settings ثم Plugins فعّل **Muse-Godot Bridge**.
4. تظهر لوحة **Muse Bridge** في الجهة اليمنى: اترك العنوان
   `ws://127.0.0.1:8765`، الصق الرمز نفسه، واضغط **Connect / Disconnect**.
5. عند نجاح الاتصال تقرأ الحالة `Status: connected`، وفي Termux ترى
   `Godot plugin connected`.

## 3. الوكيل

أي عميل MCP يشير إلى:

```
BRIDGE_TOKEN=الرمز-نفسه python3 server/mcp_server.py
```

أو مباشرة HTTP JSON-RPC إلى `POST http://127.0.0.1:8765/rpc` مع ترويسة
`Authorization: Bearer الرمز`.

## 4. أول اختبار

اطلب من الوكيل: اقرأ شجرة المشهد، ثم أضف زراً باسم PlayButton، واربط
إشارته pressed بدالة عندك، واحفظ. راقب العقدة تظهر في المحرر، وجرّب
Ctrl+Z للتراجع عن أي خطوة.

## أمان

الخادم مربوط على الهاتف نفسه فقط (`127.0.0.1`) ويرفض العمل دون رمز.
لا تعرضه للإنترنت مباشرة. إن احتجت وصولاً عن بعد فاستخدم نفقاً آمناً
تتحكم فيه أنت، ولا تشارك الرمز مع أحد.

## مشاكل شائعة

- الحالة لا تتصل: تأكد أن الخادم يعمل في Termux وأن الرمز مطابق حرفياً.
- `plugin not connected` عند الوكيل: الإضافة غير متصلة؛ اضغط Connect.
- أغلق أندرويد Termux في الخلفية: استثنه من تحسين البطارية أثناء الجلسة.
