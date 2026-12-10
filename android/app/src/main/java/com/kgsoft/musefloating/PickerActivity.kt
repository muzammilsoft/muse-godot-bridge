package com.kgsoft.musefloating

import android.app.Activity
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Bundle
import android.widget.Toast
import java.io.ByteArrayOutputStream

/** Transparent picker: choose an image, shrink it, send via chat channel. */
class PickerActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val i = Intent(Intent.ACTION_GET_CONTENT).apply { type = "image/*" }
        @Suppress("DEPRECATION") startActivityForResult(i, 7)
    }
    @Deprecated("picker")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        val uri: Uri? = data?.data
        if (resultCode != RESULT_OK || uri == null) { finish(); return }
        Thread {
            try {
                val bytes = contentResolver.openInputStream(uri)!!.readBytes()
                var bmp = BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
                val maxSide = 1280
                if (maxOf(bmp.width, bmp.height) > maxSide) {
                    val scale = maxSide.toFloat() / maxOf(bmp.width, bmp.height)
                    bmp = Bitmap.createScaledBitmap(bmp,
                        (bmp.width * scale).toInt(), (bmp.height * scale).toInt(), true)
                }
                val out = ByteArrayOutputStream()
                bmp.compress(Bitmap.CompressFormat.JPEG, 80, out)
                ChatClient.sendImage(this, out.toByteArray(), "") { ok, _ ->
                    runOnUiThread {
                        Toast.makeText(this, if (ok) "أُرسلت الصورة" else "فشل إرسال الصورة",
                            Toast.LENGTH_SHORT).show()
                        finish()
                    }
                }
            } catch (e: Exception) {
                runOnUiThread {
                    Toast.makeText(this, "تعذر قراءة الصورة", Toast.LENGTH_SHORT).show()
                    finish()
                }
            }
        }.start()
    }
}
