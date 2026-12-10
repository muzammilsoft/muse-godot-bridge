package com.kgsoft.musefloating

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.Gravity
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast

class MainActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val prefs = ChatClient.prefs(this)
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 48, 48, 48)
            layoutDirection = android.view.View.LAYOUT_DIRECTION_RTL
        }
        fun label(t: String, size: Float = 16f) = TextView(this).apply {
            text = t; textSize = size; gravity = Gravity.START
        }
        root.addView(label("Muse Floating Assistant (unofficial)", 20f))
        root.addView(label("تطبيق غير رسمي من KG Solutions للمراسلة العائمة فوق محرر Godot عبر خادم الجسر. ليس من Meta ولا يمثلها.", 14f))
        root.addView(label("عنوان خادم الجسر:"))
        val server = EditText(this).apply {
            setText(prefs.getString("server", "http://127.0.0.1:8765"))
            hint = "http://127.0.0.1:8765"
        }
        root.addView(server)
        root.addView(label("رمز الجسر:"))
        val token = EditText(this).apply {
            setText(prefs.getString("token", ""))
            hint = "الرمز نفسه في Termux وGodot"
        }
        root.addView(token)
        root.addView(label("اقتران ديناميكي: الصق كود الجلسة الذي يطبعه الخادم عند بدئه، أو افتح رابط الاقتران العميق، فيتصل التطبيق وحده ويحفظ الخادم والرمز. بعدها يعيد الاتصال تلقائياً بآخر خادم معروف."))
        val pairCode = EditText(this).apply { hint = "كود الاقتران (8 أحرف)" }
        root.addView(pairCode)
        val pairStatus = label("")
        root.addView(Button(this).apply {
            text = "اقتران الآن"
            setOnClickListener {
                ChatClient.pair(this@MainActivity, server.text.toString(),
                    pairCode.text.toString()) { ok, info ->
                    runOnUiThread {
                        if (ok) {
                            server.setText(ChatClient.base(this@MainActivity))
                            token.setText(ChatClient.token(this@MainActivity))
                            pairStatus.text = "تم الاقتران، سيعيد الاتصال تلقائياً"
                        } else pairStatus.text = "فشل الاقتران: $info"
                    }
                }
            }
        })
        root.addView(pairStatus)
        // Deep link: musefloating://pair?server=...&code=...
        intent?.data?.let { uri ->
            val srv = uri.getQueryParameter("server")
            val code = uri.getQueryParameter("code")
            if (srv != null && code != null) {
                server.setText(srv); pairCode.setText(code)
                ChatClient.pair(this, srv, code) { ok, info ->
                    runOnUiThread {
                        pairStatus.text = if (ok) "تم الاقتران من الرابط"
                            else "فشل الاقتران: $info"
                        if (ok) token.setText(ChatClient.token(this@MainActivity))
                    }
                }
            }
        }
        if (prefs.getBoolean("paired", false)) {
            ChatClient.health(this) { ok ->
                runOnUiThread {
                    pairStatus.text = if (ok) "متصل بآخر خادم معروف"
                        else "آخر خادم معروف غير متاح الآن، سيعيد المحاولة عند بدء الجلسة"
                }
            }
        }
        root.addView(Button(this).apply {
            text = "حفظ الإعدادات"
            setOnClickListener {
                prefs.edit().putString("server", server.text.toString().trim())
                    .putString("token", token.text.toString().trim()).apply()
                Toast.makeText(this@MainActivity, "حُفظت الإعدادات", Toast.LENGTH_SHORT).show()
            }
        })
        root.addView(Button(this).apply {
            text = "منح إذن الظهور فوق التطبيقات (مرة واحدة)"
            setOnClickListener {
                if (!Settings.canDrawOverlays(this@MainActivity)) {
                    startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                        Uri.parse("package:$packageName")))
                } else Toast.makeText(this@MainActivity, "الإذن ممنوح", Toast.LENGTH_SHORT).show()
            }
        })
        root.addView(Button(this).apply {
            text = "تشغيل الدائرة العائمة"
            setOnClickListener {
                if (!Settings.canDrawOverlays(this@MainActivity)) {
                    Toast.makeText(this@MainActivity, "امنح إذن الظهور فوق التطبيقات أولاً", Toast.LENGTH_LONG).show()
                    return@setOnClickListener
                }
                prefs.edit().putString("server", server.text.toString().trim())
                    .putString("token", token.text.toString().trim()).apply()
                val i = Intent(this@MainActivity, FloatingService::class.java)
                if (Build.VERSION.SDK_INT >= 26) startForegroundService(i) else startService(i)
                Toast.makeText(this@MainActivity, "افتح Godot واضغط الدائرة", Toast.LENGTH_SHORT).show()
            }
        })
        root.addView(Button(this).apply {
            text = "إيقاف الدائرة العائمة"
            setOnClickListener { stopService(Intent(this@MainActivity, FloatingService::class.java)) }
        })
        root.addView(label("بدء جلسة: شغّل خادم الجسر في Termux، افتح Godot واتصل بالإضافة، ثم اطلب من Muse في قناته أن يترقب رسائل هذه القناة. يمكنك إرسال عدة رسائل متتالية دون انتظار الرد، وزر الإيقاف يلغي الرد المنتظر.", 14f))
        setContentView(ScrollView(this).apply { addView(root) })
    }
}
