package com.kgsoft.musefloating

import android.content.Context
import android.util.Base64
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

/** Talks to the bridge server chat channel. Unofficial app, own protocol. */
object ChatClient {
    fun prefs(ctx: Context) = ctx.getSharedPreferences("floating", Context.MODE_PRIVATE)
    fun base(ctx: Context): String =
        (prefs(ctx).getString("server", "http://127.0.0.1:8765") ?: "").trimEnd('/')
    fun token(ctx: Context): String = prefs(ctx).getString("token", "") ?: ""

    private fun request(ctx: Context, path: String, payload: JSONObject?): JSONObject {
        val conn = URL(base(ctx) + path).openConnection() as HttpURLConnection
        conn.connectTimeout = 8000
        conn.readTimeout = 15000
        conn.setRequestProperty("Authorization", "Bearer " + token(ctx))
        if (payload != null) {
            conn.requestMethod = "POST"
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json")
            conn.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }
        }
        val stream = if (conn.responseCode in 200..299) conn.inputStream else conn.errorStream
        val text = BufferedReader(InputStreamReader(stream, Charsets.UTF_8)).readText()
        if (conn.responseCode !in 200..299) throw RuntimeException("HTTP ${conn.responseCode}: $text")
        return JSONObject(text)
    }

    fun sendText(ctx: Context, text: String, done: (Boolean, String) -> Unit) {
        thread {
            try {
                val r = request(ctx, "/chat/messages",
                    JSONObject().put("role", "user").put("text", text))
                done(true, r.getJSONObject("message").getString("id"))
            } catch (e: Exception) { done(false, e.message ?: "error") }
        }
    }

    fun sendImage(ctx: Context, jpeg: ByteArray, caption: String, done: (Boolean, String) -> Unit) {
        thread {
            try {
                val r = request(ctx, "/chat/messages", JSONObject()
                    .put("role", "user").put("text", caption)
                    .put("image_base64", Base64.encodeToString(jpeg, Base64.NO_WRAP))
                    .put("image_mime", "image/jpeg"))
                done(true, r.getJSONObject("message").getString("id"))
            } catch (e: Exception) { done(false, e.message ?: "error") }
        }
    }

    fun stop(ctx: Context, done: (Boolean) -> Unit) {
        thread {
            try { request(ctx, "/chat/stop", JSONObject()); done(true) }
            catch (e: Exception) { done(false) }
        }
    }

    /** Dynamic pairing: redeem the server's one-time session code. */
    fun pair(ctx: Context, server: String, code: String, done: (Boolean, String) -> Unit) {
        thread {
            try {
                val conn = URL(server.trimEnd('/') + "/chat/pair")
                    .openConnection() as HttpURLConnection
                conn.connectTimeout = 8000; conn.readTimeout = 15000
                conn.requestMethod = "POST"; conn.doOutput = true
                conn.setRequestProperty("Content-Type", "application/json")
                conn.outputStream.use {
                    it.write(JSONObject().put("code", code.trim())
                        .toString().toByteArray(Charsets.UTF_8))
                }
                val stream = if (conn.responseCode in 200..299)
                    conn.inputStream else conn.errorStream
                val text = BufferedReader(InputStreamReader(stream, Charsets.UTF_8)).readText()
                if (conn.responseCode !in 200..299) throw RuntimeException(text)
                val r = JSONObject(text)
                prefs(ctx).edit()
                    .putString("server", r.optString("server", server))
                    .putString("token", r.getString("token"))
                    .putBoolean("paired", true).apply()
                done(true, "paired")
            } catch (e: Exception) { done(false, e.message ?: "error") }
        }
    }

    /** Auto-reconnect check against the last known server. */
    fun health(ctx: Context, done: (Boolean) -> Unit) {
        thread {
            try {
                val conn = URL(base(ctx) + "/health").openConnection() as HttpURLConnection
                conn.connectTimeout = 5000; conn.readTimeout = 5000
                done(conn.responseCode in 200..299)
            } catch (e: Exception) { done(false) }
        }
    }

    fun poll(ctx: Context, since: Long, done: (JSONObject?) -> Unit) {
        thread {
            try { done(request(ctx, "/chat/messages?since=$since", null)) }
            catch (e: Exception) { done(null) }
        }
    }
}
