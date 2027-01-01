package com.fza3ha.skyv

import android.content.Context
import android.content.SharedPreferences
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.util.TypedValue
import android.view.View

/** skyV palettes (same brand tokens as the desktop app). */
data class Palette(
    val bg: String, val panel: String, val field: String, val line: String,
    val text: String, val muted: String, val accent: String, val onAccent: String,
    val btn: String, val green: String, val red: String
)

object Palettes {
    val dark = Palette(
        "#1C1D20", "#26282C", "#17181A", "#3B3E44", "#EDEAE3", "#9A9DA3",
        "#2F7FFF", "#FFFFFF", "#373A40", "#7FA66A", "#CF6A5B"
    )
    val light = Palette(
        "#E7E8E4", "#FAFAF8", "#FFFFFF", "#C9CBC5", "#202226", "#62666D",
        "#0061FB", "#FFFFFF", "#DDDFD9", "#3F7A3A", "#A93C2E"
    )
    fun of(mode: String): Palette = if (mode == "light") light else dark
}

fun color(hex: String): Int = Color.parseColor(hex)

/** Pal.bg at [alpha] opacity: wallpaper hints through but text stays readable in both modes. */
fun translucent(hex: String, alpha: Int = 205): Int {
    val c = Color.parseColor(hex)
    return Color.argb(alpha, Color.red(c), Color.green(c), Color.blue(c))
}

fun Context.dp(v: Float): Int =
    TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, resources.displayMetrics).toInt()

fun roundedBg(fill: Int, stroke: Int = Color.TRANSPARENT, radiusDp: Float = 16f, ctx: Context): GradientDrawable {
    val d = GradientDrawable()
    d.shape = GradientDrawable.RECTANGLE
    d.cornerRadius = ctx.dp(radiusDp).toFloat()
    d.setColor(fill)
    if (stroke != Color.TRANSPARENT) d.setStroke(ctx.dp(1f), stroke)
    return d
}

fun pillBg(fill: Int, stroke: Int = Color.TRANSPARENT, ctx: Context): GradientDrawable {
    val d = roundedBg(fill, stroke, 50f, ctx)
    return d
}

class Prefs(ctx: Context) {
    private val sp: SharedPreferences = ctx.getSharedPreferences("skyV", Context.MODE_PRIVATE)
    var lang: String
        get() = sp.getString("lang", "ar") ?: "ar"
        set(v) = sp.edit().putString("lang", v).apply()
    var themeMode: String
        get() = sp.getString("theme_mode", "dark") ?: "dark"
        set(v) = sp.edit().putString("theme_mode", v).apply()
    var openAfter: Boolean
        get() = sp.getBoolean("open_after", false)
        set(v) = sp.edit().putBoolean("open_after", v).apply()
}

fun View.matchWidthHeightDp(ctx: Context, heightDp: Float) {
    layoutParams = android.widget.LinearLayout.LayoutParams(
        android.widget.LinearLayout.LayoutParams.MATCH_PARENT, ctx.dp(heightDp)
    )
}
