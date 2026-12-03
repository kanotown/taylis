package jp.chikuwachat.android.ui

import android.content.ActivityNotFoundException
import android.content.Context
import android.util.Log
import androidx.browser.customtabs.CustomTabsIntent
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Description
import androidx.compose.material.icons.outlined.DesignServices
import androidx.compose.material.icons.outlined.Map
import androidx.compose.material.icons.outlined.Slideshow
import androidx.compose.material.icons.outlined.SmartDisplay
import androidx.compose.material.icons.outlined.TableChart
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import jp.chikuwachat.android.L10n
import jp.chikuwachat.android.R
import jp.chikuwachat.android.app.AppController

/**
 * M223 (docs/WIKI.md §34.3-5): an allowed provider's bookmark on the phone. The phones never put a provider in a web view
 * of their own: the card shows the provider's name and an icon the app draws, the title the server's link preview fetched
 * (GET /link-previews: the server's request; the provider's picture is never loaded) and the host, and 「▶ 開く」 opens the
 * URL as written in Custom Tabs. Nothing is asked of the provider before that tap.
 */
object EmbedCards {
    /** The card's last line: the URL's host without `www.` (as written; null when there is none). */
    fun host(url: String): String? {
        val host = runCatching { java.net.URI(url).host }.getOrNull()
            ?: url.substringAfter("://", "").substringBefore('/').substringBefore('?').substringBefore('#').substringAfter('@').substringBefore(':')
        return host.lowercase().removePrefix("www.").ifEmpty { null }
    }

    /** The picture for the provider's `icon` kind (video, map, document, slides, sheet, design). */
    fun icon(kind: String): ImageVector = when (kind) {
        "video" -> Icons.Outlined.SmartDisplay
        "map" -> Icons.Outlined.Map
        "slides" -> Icons.Outlined.Slideshow
        "sheet" -> Icons.Outlined.TableChart
        "design" -> Icons.Outlined.DesignServices
        else -> Icons.Outlined.Description
    }
}

/**
 * Opens an http(s) [url] in the in-app browser (Custom Tabs; without a Custom Tabs browser the intent goes to the default
 * one, as the sign-in page does). False when it is not a web address or nothing could open it.
 */
fun openInAppBrowser(context: Context, url: String): Boolean {
    if (!SafeLinks.isWeb(url)) return false
    return try {
        CustomTabsIntent.Builder().setShowTitle(true).build().launchUrl(context, url.toUri())
        true
    } catch (_: ActivityNotFoundException) {
        false
    } catch (e: RuntimeException) {
        Log.w("EmbedCards", "could not open $url", e)
        false
    }
}

/** M223: an allowed provider's bookmark ([BodyBlock.Bookmark.embed]): its card, 「▶ 開く」 opening the URL as written. */
@Composable
fun EmbedBlock(url: String, embed: EmbedMatch, controller: AppController) {
    // The title from the server's link preview, the same one a plain bookmark's card shows (asked when the block comes near).
    LaunchedEffect(url) { controller.loadLinkPreview(url) }
    val title = controller.linkPreviews[url]?.title?.trim()?.takeIf { it.isNotEmpty() }
    val context = LocalContext.current
    val uriHandler = LocalUriHandler.current
    val provider = embed.provider
    val name = EmbedProviders.name(provider, L10n.language)
    val host = EmbedCards.host(url)
    val open = { if (!openInAppBrowser(context, url)) SafeLinks.open(uriHandler, url) }
    val openLabel = stringResource(R.string.docs_embed_open_label, name)
    val shape = RoundedCornerShape(8.dp)
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    Row(
        Modifier.padding(vertical = 4.dp).widthIn(max = 420.dp).fillMaxWidth().clip(shape)
            .border(1.dp, MaterialTheme.colorScheme.outlineVariant, shape)
            .clickable(role = Role.Button, onClickLabel = openLabel) { open() }
            .padding(start = 12.dp, top = 10.dp, bottom = 10.dp, end = 8.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Box(
            Modifier.size(40.dp).clip(RoundedCornerShape(8.dp)).background(MaterialTheme.colorScheme.surfaceVariant),
            contentAlignment = Alignment.Center,
        ) { Icon(EmbedCards.icon(provider.icon), contentDescription = null, tint = muted, modifier = Modifier.size(22.dp)) }
        Column(Modifier.weight(1f)) {
            Text(name, style = MaterialTheme.typography.labelSmall, color = muted, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (title != null) {
                Text(title, style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.SemiBold, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 2.dp))
            } else {
                Text(url, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 2.dp))
            }
            host?.let { Text(it, style = MaterialTheme.typography.labelSmall, color = muted, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 2.dp)) }
        }
        FilledTonalButton(onClick = { open() }, modifier = Modifier.semantics { contentDescription = openLabel }) {
            Text(stringResource(R.string.docs_embed_open), maxLines = 1)
        }
    }
}
