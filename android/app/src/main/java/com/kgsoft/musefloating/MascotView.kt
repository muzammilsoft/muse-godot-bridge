package com.kgsoft.musefloating

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.view.View

/** Original diamond mascot for this unofficial app. Not a Meta logo. */
class MascotView(ctx: Context) : View(ctx) {
    private val fill = Paint(Paint.ANTI_ALIAS_FLAG)
    private val stroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE; strokeCap = Paint.Cap.ROUND
    }
    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val w = width.toFloat(); val h = height.toFloat()
        val cx = w / 2; val cy = h / 2; val r = minOf(w, h) / 2
        fill.color = Color.parseColor("#0B1E3A")
        canvas.drawCircle(cx, cy, r, fill)
        val diamond = Path().apply {
            moveTo(cx, cy - r * 0.78f); lineTo(cx + r * 0.78f, cy)
            lineTo(cx, cy + r * 0.78f); lineTo(cx - r * 0.78f, cy); close()
        }
        fill.color = Color.parseColor("#2E9BFF")
        canvas.drawPath(diamond, fill)
        fill.color = Color.WHITE
        canvas.drawCircle(cx - r * 0.28f, cy - r * 0.12f, r * 0.10f, fill)
        canvas.drawCircle(cx + r * 0.28f, cy - r * 0.12f, r * 0.10f, fill)
        stroke.color = Color.WHITE; stroke.strokeWidth = r * 0.09f
        canvas.drawArc(cx - r * 0.34f, cy + r * 0.02f, cx + r * 0.34f,
            cy + r * 0.52f, 20f, 140f, false, stroke)
    }
}
