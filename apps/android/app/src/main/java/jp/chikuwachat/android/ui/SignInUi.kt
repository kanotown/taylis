package jp.chikuwachat.android.ui

import android.content.ActivityNotFoundException
import android.content.Context
import androidx.browser.customtabs.CustomTabsIntent
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Business
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import jp.chikuwachat.android.R
import jp.chikuwachat.android.app.GoogleButtonText

/**
 * The Google button of the login, the invite and 「ログイン方法」 (docs/SSO.md §6, docs/SIGN_IN.md §9): the organisation's
 * own login with a neutral building mark, else Google's "G" beside Google's words; a second, smaller line when set.
 */
@Composable
fun GoogleButton(text: GoogleButtonText, enabled: Boolean, modifier: Modifier = Modifier, onClick: () -> Unit) {
    OutlinedButton(onClick = onClick, enabled = enabled, modifier = modifier.fillMaxWidth()) {
        if (text.organization) {
            Icon(Icons.Outlined.Business, contentDescription = null, modifier = Modifier.size(20.dp))
        } else {
            Image(painterResource(R.drawable.ic_google_g), contentDescription = null, modifier = Modifier.size(18.dp))
        }
        Spacer(Modifier.width(10.dp))
        val subtitle = text.subtitle
        if (subtitle == null) {
            Text(text.title)
        } else {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Text(text.title, textAlign = TextAlign.Center)
                Text(subtitle, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = TextAlign.Center)
            }
        }
    }
}

/**
 * M48 (docs/SSO.md §1, §6): Google's page opens in a Custom Tab, never in a WebView (Google refuses embedded ones). Without
 * a Custom Tabs browser the intent goes to the default browser; false when nothing can open it.
 */
fun openSignInPage(context: Context, url: String): Boolean = try {
    CustomTabsIntent.Builder().setShowTitle(true).build().launchUrl(context, url.toUri())
    true
} catch (_: ActivityNotFoundException) {
    false
}
