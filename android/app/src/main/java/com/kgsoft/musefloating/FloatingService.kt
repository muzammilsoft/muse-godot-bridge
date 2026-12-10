package com.kgsoft.musefloating

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.ImageButton
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import org.json.JSONObject
import kotlin.math.abs

/**
 * Muse Floating Assistant (unofficial): a draggable mascot bubble that
 * opens a resizable chat panel over the Godot editor. Unofficial app,
 * not from Meta. Sends never wait for a reply; stop cancels pending.
 */
class FloatingService : Service() {
    private lateinit var wm: WindowManager
    private var bubble: MascotView? = null
    private var panel: LinearLayout? = null
    private lateinit var bubbleParams: WindowManager.LayoutParams
    private lateinit var panelParams: WindowManager.LayoutParams
    private var messagesBox: LinearLayout? = null
    private var scroll: ScrollView? = null
    private var statusView: TextView? = null
    private var lastSeq = 0L
    private val seenIds = HashSet<String>()
    private val handler = Handler(Looper.getMainLooper())
    private var polling = false
    // Dynamic scaling: every text/icon registers its base size at the
    // reference panel width (320dp); resizing rescales ALL of them,
    // down to tiny text, instead of keeping fixed sizes.
    private val scalableText = mutableListOf<Pair<TextView, Float>>()
    private val scalableIcons = mutableListOf<ImageButton>()
    private var uiScale = 1f

    private fun regText(v: TextView, baseSp: Float): TextView {
        scalableText.add(v to baseSp); v.textSize = baseSp * uiScale; return v
    }
    private fun applyUiScale(panelWidthPx: Int) {
        uiScale = (panelWidthPx / dp(320).toFloat()).coerceIn(0.4f, 1.4f)
        for ((v, base) in scalableText) v.textSize = base * uiScale
        val iconPx = dp((40 * uiScale).toInt().coerceAtLeast(18))
        for (b in scalableIcons) {
            b.layoutParams = LinearLayout.LayoutParams(iconPx, iconPx)
            val pad = dp((8 * uiScale).toInt().coerceAtLeast(3))
            b.setPadding(pad, pad, pad, pad)
        }
    }
    private fun iconButton(res: Int, desc: String, action: () -> Unit): ImageButton {
        val b = ImageButton(this).apply {
            setImageResource(res); contentDescription = desc
            background = GradientDrawable().apply {
                setColor(Color.parseColor("#14508C")); cornerRadius = dp(10).toFloat()
            }
            scaleType = android.widget.ImageView.ScaleType.FIT_CENTER
            setOnClickListener { action() }
        }
        scalableIcons.add(b); return b
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        wm = getSystemService(WINDOW_SERVICE) as WindowManager
        startForegroundWithNotification()
        showBubble()
        startPolling()
    }

    private fun startForegroundWithNotification() {
        val channelId = "floating"
        if (Build.VERSION.SDK_INT >= 26) {
            val nm = getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(NotificationChannel(channelId,
                "Muse Floating Assistant (unofficial)", NotificationManager.IMPORTANCE_LOW))
        }
        val builder = if (Build.VERSION.SDK_INT >= 26)
            Notification.Builder(this, channelId) else Notification.Builder(this)
        val notification = builder
            .setContentTitle("Muse Floating Assistant (unofficial)")
            .setContentText("الدائرة العائمة تعمل فوق المحرر")
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .build()
        startForeground(42, notification)
    }

    private fun overlayParams(w: Int, h: Int, focusable: Boolean): WindowManager.LayoutParams {
        val type = if (Build.VERSION.SDK_INT >= 26)
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
        else @Suppress("DEPRECATION") WindowManager.LayoutParams.TYPE_PHONE
        var flags = WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL
        if (!focusable) flags = flags or WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
        return WindowManager.LayoutParams(w, h, type, flags, PixelFormat.TRANSLUCENT).apply {
            gravity = Gravity.TOP or Gravity.START
        }
    }

    private fun showBubble() {
        if (bubble != null) return
        val prefs = ChatClient.prefs(this)
        bubbleParams = overlayParams(dp(64), dp(64), false).apply {
            x = prefs.getInt("bubble_x", dp(16)); y = prefs.getInt("bubble_y", dp(160))
        }
        val view = MascotView(this)
        var downX = 0f; var downY = 0f; var startX = 0; var startY = 0; var moved = false
        view.setOnTouchListener { _, e ->
            when (e.action) {
                MotionEvent.ACTION_DOWN -> {
                    downX = e.rawX; downY = e.rawY
                    startX = bubbleParams.x; startY = bubbleParams.y; moved = false; true
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = (e.rawX - downX).toInt(); val dy = (e.rawY - downY).toInt()
                    if (abs(dx) + abs(dy) > dp(8)) moved = true
                    bubbleParams.x = startX + dx; bubbleParams.y = startY + dy
                    wm.updateViewLayout(view, bubbleParams); true
                }
                MotionEvent.ACTION_UP -> {
                    prefs.edit().putInt("bubble_x", bubbleParams.x)
                        .putInt("bubble_y", bubbleParams.y).apply()
                    if (!moved) togglePanel()
                    true
                }
                else -> false
            }
        }
        bubble = view
        wm.addView(view, bubbleParams)
    }

    private fun togglePanel() {
        if (panel == null) showPanel() else hidePanel()
    }

    private fun hidePanel() {
        panel?.let { wm.removeView(it) }
        panel = null; messagesBox = null; scroll = null
        scalableText.clear(); scalableIcons.clear()
    }

    private fun showPanel() {
        val prefs = ChatClient.prefs(this)
        val width = prefs.getInt("panel_w", dp(320))
        val height = prefs.getInt("panel_h", dp(440))
        panelParams = overlayParams(width, height, true).apply {
            x = prefs.getInt("panel_x", dp(16)); y = prefs.getInt("panel_y", dp(90))
        }
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            layoutDirection = View.LAYOUT_DIRECTION_RTL
            background = GradientDrawable().apply {
                setColor(Color.parseColor("#0B1E3A")); cornerRadius = dp(16).toFloat()
                setStroke(dp(2), Color.parseColor("#2E9BFF"))
            }
            setPadding(dp(10), dp(8), dp(10), dp(8))
        }
        // Header: drag to move, collapse to bubble.
        val header = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val title = TextView(this).apply {
            text = "Muse Floating Assistant (unofficial)"
            setTextColor(Color.WHITE)
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        statusView = TextView(this).apply {
            text = "…"; setTextColor(Color.parseColor("#8FD0FF"))
        }
val collapse = iconButton(R.drawable.ic_collapse, "طي") { hidePanel() }
        regText(title, 13f); regText(statusView!!, 12f)
        header.addView(title); header.addView(statusView); header.addView(collapse)
        var downX = 0f; var downY = 0f; var startX = 0; var startY = 0
        header.setOnTouchListener { _, e ->
            when (e.action) {
                MotionEvent.ACTION_DOWN -> {
                    downX = e.rawX; downY = e.rawY
                    startX = panelParams.x; startY = panelParams.y; true
                }
                MotionEvent.ACTION_MOVE -> {
                    panelParams.x = startX + (e.rawX - downX).toInt()
                    panelParams.y = startY + (e.rawY - downY).toInt()
                    wm.updateViewLayout(root, panelParams); true
                }
                MotionEvent.ACTION_UP -> {
                    prefs.edit().putInt("panel_x", panelParams.x)
                        .putInt("panel_y", panelParams.y).apply(); true
                }
                else -> false
            }
        }
        root.addView(header)

        messagesBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        scroll = ScrollView(this).apply {
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f)
            addView(messagesBox)
        }
        root.addView(scroll)

        val inputRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val input = EditText(this).apply {
            hint = "اكتب توجيهك…"; setTextColor(Color.WHITE)
            setHintTextColor(Color.parseColor("#9DB8D8"))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        regText(input, 15f)
        val send = iconButton(R.drawable.ic_send, "إرسال") {
                val text = input.text.toString().trim()
                if (text.isEmpty()) return@iconButton
                input.setText("")  // send several in a row; never wait for a reply
                ChatClient.sendText(this@FloatingService, text) { ok, info ->
                    handler.post {
                        if (!ok) Toast.makeText(this@FloatingService,
                            "فشل الإرسال: $info", Toast.LENGTH_SHORT).show()
                        pollNow()
                    }
                }
        }
        val image = iconButton(R.drawable.ic_image, "صورة") {
            startActivity(Intent(this@FloatingService, PickerActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        }
        val stop = iconButton(R.drawable.ic_stop, "إيقاف") {
                ChatClient.stop(this@FloatingService) { ok ->
                    handler.post {
                        Toast.makeText(this@FloatingService,
                            if (ok) "أُوقف الرد المنتظر" else "فشل الإيقاف",
                            Toast.LENGTH_SHORT).show()
                        pollNow()
                    }
                }
        }
        inputRow.addView(input); inputRow.addView(send)
        inputRow.addView(image); inputRow.addView(stop)
        root.addView(inputRow)

        // Resize handle: drag to resize, unlike fixed Messenger heads.
        val handle = TextView(this).apply {
            text = "⤡"; setTextColor(Color.parseColor("#8FD0FF"))
            gravity = Gravity.END
        }
        var rDownX = 0f; var rDownY = 0f; var rStartW = 0; var rStartH = 0
        handle.setOnTouchListener { _, e ->
            when (e.action) {
                MotionEvent.ACTION_DOWN -> {
                    rDownX = e.rawX; rDownY = e.rawY
                    rStartW = panelParams.width; rStartH = panelParams.height; true
                }
                MotionEvent.ACTION_MOVE -> {
                    panelParams.width = maxOf(dp(150), rStartW + (e.rawX - rDownX).toInt())
                    panelParams.height = maxOf(dp(180), rStartH + (e.rawY - rDownY).toInt())
                    wm.updateViewLayout(root, panelParams); applyUiScale(panelParams.width); true
                }
                MotionEvent.ACTION_UP -> {
                    prefs.edit().putInt("panel_w", panelParams.width)
                        .putInt("panel_h", panelParams.height).apply(); true
                }
                else -> false
            }
        }
        regText(handle, 14f)
        root.addView(handle)
        applyUiScale(width)

        panel = root
        wm.addView(root, panelParams)
        lastSeq = 0; seenIds.clear()
        pollNow()
    }

    private fun appendMessage(msg: JSONObject) {
        val box = messagesBox ?: return
        val id = msg.optString("id")
        if (!seenIds.add(id)) return
        val mine = msg.optString("role") == "user"
        val text = msg.optString("text")
        val hasImage = !msg.isNull("image") && msg.optString("image").isNotEmpty()
        val status = msg.optString("status")
        val label = TextView(this).apply {
            this.text = (if (hasImage) "🖼 " else "") + text +
                if (status == "cancelled") " (أُلغي)" else ""
            setTextColor(Color.WHITE)
            setPadding(dp(10), dp(6), dp(10), dp(6))
            background = GradientDrawable().apply {
                setColor(Color.parseColor(if (mine) "#14508C" else "#1B3A63"))
                cornerRadius = dp(12).toFloat()
            }
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                gravity = if (mine) Gravity.START else Gravity.END
                setMargins(dp(4), dp(3), dp(4), dp(3))
            }
        }
regText(label, 14f)
        box.addView(label)
        scroll?.post { scroll?.fullScroll(View.FOCUS_DOWN) }
    }

    private fun pollNow() {
        ChatClient.poll(this, lastSeq) { result ->
            handler.post {
                if (result == null) {
                    statusView?.text = "غير متصل"
                    return@post
                }
                val msgs = result.optJSONArray("messages")
                if (msgs != null) {
                    for (i in 0 until msgs.length()) {
                        val m = msgs.getJSONObject(i)
                        lastSeq = maxOf(lastSeq, m.optLong("seq"))
                        appendMessage(m)
                    }
                }
                val st = result.optJSONObject("status")
                statusView?.text = when {
                    st == null -> "متصل"
                    st.optBoolean("watching") -> "يترقب ●"
                    st.optInt("pending") > 0 -> "بانتظار الجلسة"
                    else -> "متصل"
                }
            }
        }
    }

    private fun startPolling() {
        if (polling) return
        polling = true
        val tick = object : Runnable {
            override fun run() {
                if (panel != null) pollNow()
                handler.postDelayed(this, 2000)
            }
        }
        handler.post(tick)
    }

    override fun onDestroy() {
        hidePanel()
        bubble?.let { wm.removeView(it) }
        bubble = null
        super.onDestroy()
    }
}
