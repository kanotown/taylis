package jp.chikuwachat.android.ui

import androidx.compose.ui.graphics.Color

/**
 * M230 (docs/WIKI.md §34.26, apps/shared/inline-format.json `color.palette`): the canvas dialect's nine colours — a text
 * colour (`{red}text{/}`, [BodyToken.Color]) drawn on the page and a background colour (`=={red}text==`,
 * [BodyToken.Highlight]'s `color`) behind the page's text, each for the light and the dark theme. Notion's palette with
 * the light text colours darkened and the light backgrounds a little stronger (every text colour 4.5:1 or more on its
 * page, the page's text 7:1 or more on every background), as the desktop's app.css and the iPhone's. The names are the
 * callouts' (`tone=`, [CalloutTone]) in the menus' order. InlineFormatTest keeps the values equal to the shared file.
 */
object TextColors {
    /** One colour's values as opaque ARGB: its text and its background, in the light and the dark theme. */
    data class Tones(val textLight: Long, val textDark: Long, val backgroundLight: Long, val backgroundDark: Long)

    val palette: Map<CalloutTone, Tones> = mapOf(
        CalloutTone.GRAY to Tones(0xFF73726E, 0xFF9B9B9B, 0xFFEEEEEC, 0xFF2F2F2F),
        CalloutTone.BROWN to Tones(0xFF966450, 0xFFBA856F, 0xFFF3EAE6, 0xFF4A3228),
        CalloutTone.ORANGE to Tones(0xFFAA5604, 0xFFC77D48, 0xFFFBE7D4, 0xFF5C3B23),
        CalloutTone.YELLOW to Tones(0xFF966A08, 0xFFCA9849, 0xFFFAEFC8, 0xFF564328),
        CalloutTone.GREEN to Tones(0xFF3D7B59, 0xFF529E72, 0xFFE3F0E2, 0xFF243D30),
        CalloutTone.BLUE to Tones(0xFF2E75A0, 0xFF379AD3, 0xFFDDEDF6, 0xFF143A4E),
        CalloutTone.PURPLE to Tones(0xFF8659A9, 0xFFA673D9, 0xFFEEE6F6, 0xFF3C2D49),
        CalloutTone.PINK to Tones(0xFFB24280, 0xFFD15796, 0xFFF8E4EE, 0xFF4E2C3C),
        CalloutTone.RED to Tones(0xFFC23E39, 0xFFE2605D, 0xFFFBE1E0, 0xFF522E2A),
    )

    /** The text colour [name] in the light or the dark theme; null for a name that is not one of the nine. */
    fun text(name: String, dark: Boolean): Color? =
        CalloutTone.of(name)?.let { palette.getValue(it) }?.let { Color(if (dark) it.textDark else it.textLight) }

    /** The background colour [name] in the light or the dark theme; null for a name that is not one of the nine. */
    fun background(name: String, dark: Boolean): Color? =
        CalloutTone.of(name)?.let { palette.getValue(it) }?.let { Color(if (dark) it.backgroundDark else it.backgroundLight) }
}
