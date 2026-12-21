package jp.chikuwachat.android.ui

import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Edit
import androidx.compose.ui.graphics.vector.ImageVector
import jp.chikuwachat.android.L10n
import jp.chikuwachat.android.R

/**
 * MOBILE_UI.md §37: a place a link (`<server>/<key>`, [Permalink.placeKey]) opens on this phone, as its own tile or tab
 * opens it ([MainTabs.landPlace]): a home tile's page (the tile's nav key is the place's key), the DM or the activity
 * tab, or my own times (its conversation). The keys with none ([of] is null: 「関連研究」 and 「AI の仕事」, the desktop's
 * own places) stay ordinary links, which open in the browser.
 */
sealed interface PhonePlace {
    val key: String

    data class Tile(val tile: HomeTile) : PhonePlace {
        override val key: String get() = tile.navKey
    }

    data object Dms : PhonePlace {
        override val key: String get() = "dms"
    }

    data object Activity : PhonePlace {
        override val key: String get() = "activity"
    }

    data object MyTimes : PhonePlace {
        override val key: String get() = "my-times"
    }

    /** The name it goes by here: the tile's, the tab's, 「自分の times」. */
    val label: String get() = when (this) {
        is Tile -> tile.label
        Dms -> MainTab.DM.label
        Activity -> MainTab.ACTIVITY.label
        MyTimes -> L10n.str(R.string.place_link_my_times)
    }

    /** Its icon here: the tile's, the tab's (as in the bar, not selected), the 「自分の times に書く」 menu item's. */
    val icon: ImageVector get() = when (this) {
        is Tile -> tileIcon(tile)
        Dms -> tabIcons(MainTab.DM).second
        Activity -> tabIcons(MainTab.ACTIVITY).second
        MyTimes -> Icons.Default.Edit
    }

    companion object {
        /** The place for a key of [Permalink.PLACE_KEYS]; null for one this phone has no screen for. */
        fun of(key: String): PhonePlace? = when (key) {
            Dms.key -> Dms
            Activity.key -> Activity
            MyTimes.key -> MyTimes
            else -> HomeTile.entries.firstOrNull { it.navKey == key }?.let(::Tile)
        }

        /** The place `url` is a link to on `baseUrl`, when this phone has a screen for it ([Permalink.placeKey], [of]). */
        fun link(baseUrl: String?, url: String): PhonePlace? = baseUrl?.let { Permalink.placeKey(it, url) }?.let(::of)
    }
}
