package jp.chikuwachat.android.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Star
import androidx.compose.material.icons.outlined.Edit
import androidx.compose.material.icons.outlined.Lock
import androidx.compose.material.icons.outlined.StarBorder
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.Typography
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.BiasAlignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.layout
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.isSpecified
import jp.chikuwachat.android.L10n
import jp.chikuwachat.android.R
import jp.chikuwachat.android.api.PageItem
import jp.chikuwachat.android.app.AppController
import jp.chikuwachat.android.platform.BoundedImage
import jp.chikuwachat.android.sync.WikiLook
import jp.chikuwachat.android.sync.WikiPresenceState
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/*
 * M157 (docs/WIKI.md §33, §33.7): a page's look on the phone — its cover at the top (cut at `cover_offset`, the image
 * fetched with the session), its font (serif / mono) and small text in the reader, the lock (🔒, the banner, never the
 * editor; lock and unlock for full access), ☆ (my favorites) and who else is on the page. Changing the cover and the
 * look stays on the computer (§33.7); a phone shows them.
 */

/**
 * The cover: as wide as the page, about a third of its width high, the image filling it and cut where `offset` says
 * (0 top … 100 bottom, CSS `object-position: 50% <offset>%`). The thumbnail when there is one (§33.7: enough on a phone).
 * Nothing (a blank band) until it comes, nothing at all when it cannot be read.
 */
@Composable
fun PageCover(controller: AppController, attachmentId: String, offset: Int, modifier: Modifier = Modifier) {
    var bitmap by remember(attachmentId) { mutableStateOf<ImageBitmap?>(null) }
    var failed by remember(attachmentId) { mutableStateOf(false) }
    LaunchedEffect(attachmentId, controller.mediaRetry) {
        if (bitmap != null) return@LaunchedEffect
        failed = false
        val meta = controller.canvasAttachment(attachmentId)
        if (meta == null || !meta.contentType.startsWith("image/")) { failed = true; return@LaunchedEffect }
        val path = if (meta.hasThumbnail) "/api/v1/attachments/$attachmentId/thumbnail" else "/api/v1/attachments/$attachmentId/content?inline=1"
        bitmap = runCatching {
            val bytes = controller.fetchBytes(path)
            withContext(Dispatchers.Default) { BoundedImage.image(bytes, THUMBNAIL_MAX_SIDE) }
        }.getOrNull()
        if (bitmap == null) failed = true
    }
    if (failed) return
    BoxWithConstraints(modifier.fillMaxWidth()) {
        val height = (maxWidth * 0.36f).coerceIn(132.dp, 260.dp)
        Box(
            Modifier.fillMaxWidth().height(height).background(MaterialTheme.colorScheme.surfaceVariant)
                .semantics { contentDescription = L10n.str(R.string.docs_cover_label) },
        ) {
            bitmap?.let {
                Image(
                    it, contentDescription = null, contentScale = ContentScale.Crop,
                    alignment = BiasAlignment(0f, WikiLook.coverBias(offset)), modifier = Modifier.fillMaxSize(),
                )
            }
        }
    }
}

/** Past the list's side padding (and up into its top padding): a cover from edge to edge. */
fun Modifier.bleed(horizontal: Dp, top: Dp): Modifier = layout { measurable, constraints ->
    val side = horizontal.roundToPx()
    val up = top.roundToPx()
    val width = constraints.maxWidth + side * 2
    val placeable = measurable.measure(constraints.copy(minWidth = width, maxWidth = width))
    layout(constraints.maxWidth, (placeable.height - up).coerceAtLeast(0)) { placeable.place(-side, -up) }
}

/**
 * The reader's type for the page's font and small text (WIKI.md §33.5: serif, mono; the body about 13.5 against 16 and
 * the headings a step smaller). Code keeps its own font (its style names it).
 */
fun pageTypography(base: Typography, font: String, small: Boolean): Typography {
    val family = when (WikiLook.font(font)) {
        "serif" -> FontFamily.Serif
        "mono" -> CodeFont
        else -> null
    }
    if (family == null && !small) return base
    fun TextUnit.scaled(): TextUnit = if (small && isSpecified) this * SMALL_TEXT else this
    fun TextStyle.look(): TextStyle = copy(
        fontFamily = family ?: fontFamily,
        fontSize = fontSize.scaled(),
        lineHeight = lineHeight.scaled(),
    )
    return base.copy(
        displayLarge = base.displayLarge.look(), displayMedium = base.displayMedium.look(), displaySmall = base.displaySmall.look(),
        headlineLarge = base.headlineLarge.look(), headlineMedium = base.headlineMedium.look(), headlineSmall = base.headlineSmall.look(),
        titleLarge = base.titleLarge.look(), titleMedium = base.titleMedium.look(), titleSmall = base.titleSmall.look(),
        bodyLarge = base.bodyLarge.look(), bodyMedium = base.bodyMedium.look(), bodySmall = base.bodySmall.look(),
        labelLarge = base.labelLarge.look(), labelMedium = base.labelMedium.look(), labelSmall = base.labelSmall.look(),
    )
}

/** Small text: the desktop's 13.5 px against 16 (0.84). */
private const val SMALL_TEXT = 0.85f

/**
 * Under the bar of a locked page (§33.4): who locked it and when, that it cannot be edited until unlocked; for full
 * access 「ロックを解除」, else who can. A database says its rows can still change.
 */
@Composable
fun LockBanner(controller: AppController, look: PageItem, database: Boolean, canUnlock: Boolean, onUnlock: () -> Unit) {
    val who = look.lockedBy?.let { controller.store.users[it]?.displayName } ?: stringResource(R.string.common_member)
    val whenText = YouSettings.lastUsedLabel(look.lockedAt)
    Row(
        Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.surfaceVariant).padding(start = 12.dp, end = 4.dp, top = 6.dp, bottom = 6.dp)
            .semantics { liveRegion = LiveRegionMode.Polite },
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Outlined.Lock, contentDescription = null, tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(16.dp))
        Spacer(Modifier.width(8.dp))
        Column(Modifier.weight(1f)) {
            Text(
                stringResource(if (database) R.string.docs_lock_banner_database else R.string.docs_lock_banner, who, whenText),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (!canUnlock) Text(stringResource(R.string.docs_lock_ask_full), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        if (canUnlock) TextButton(onClick = onUnlock) { Text(stringResource(R.string.docs_lock_unlock), style = MaterialTheme.typography.labelMedium) }
    }
}

/** 🔒 beside the page's place in the bar (not a button: the banner and ⋮ say and do the rest). */
@Composable
fun LockMark() {
    Icon(
        Icons.Outlined.Lock, contentDescription = stringResource(R.string.docs_lock_badge),
        tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = 4.dp).size(18.dp),
    )
}

/** ☆ in the page's bar: in my favorites (filled) or not; a tap adds or removes it. */
@Composable
fun FavoriteButton(controller: AppController, pageId: String, favorite: Boolean) {
    val scope = rememberCoroutineScope()
    var busy by remember(pageId) { mutableStateOf(false) }
    IconButton(
        onClick = {
            if (busy) return@IconButton
            busy = true
            scope.launch {
                controller.setWikiFavorite(pageId, !favorite)
                busy = false
            }
        },
    ) {
        Icon(
            if (favorite) Icons.Filled.Star else Icons.Outlined.StarBorder,
            contentDescription = stringResource(if (favorite) R.string.docs_favorite_remove else R.string.docs_favorite_add),
            tint = if (favorite) FAVORITE_STAR else MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

/** A filled star's colour (the desktop's amber). */
private val FAVORITE_STAR = Color(0xFFF5B400)

/**
 * This screen is on the page (`state`: viewing, editing; null says nothing more — gone, unreadable) while it is
 * composed: the engine sends `wiki_presence` (WIKI.md §33.3) and `left` when it goes.
 */
@Composable
fun PagePresenceEffect(controller: AppController, pageId: String, state: WikiPresenceState?) {
    val engine = controller.engine
    val holder = remember { java.util.UUID.randomUUID().toString() }
    LaunchedEffect(engine, pageId, state) { engine?.setPagePresence(pageId, holder, state) }
    DisposableEffect(engine, pageId) { onDispose { engine?.setPagePresence(pageId, holder, null) } }
}

/**
 * Who else is on the page: their pictures (three, then 「+N」), an editor's with a small pencil; a tap lists each one's
 * name and 「閲覧中 / 編集中」. An entry goes 45 s after its last refresh (looked at every second while any show).
 */
@Composable
fun PagePeopleBar(controller: AppController, pageId: String, modifier: Modifier = Modifier) {
    val store = controller.store
    val version by store.version.collectAsState()
    var tick by remember { mutableIntStateOf(0) }
    val me = store.me?.id
    val people = remember(version, tick, pageId) { store.pagePeople(pageId).filter { it.userId != me } }
    LaunchedEffect(people.isNotEmpty()) {
        while (people.isNotEmpty()) {
            delay(1_000)
            tick += 1
        }
    }
    if (people.isEmpty()) return
    fun nameOf(id: String) = store.users[id]?.displayName ?: L10n.str(R.string.common_member)
    fun line(person: jp.chikuwachat.android.sync.PagePerson) =
        L10n.str(if (person.state == WikiPresenceState.EDITING) R.string.docs_presence_editing else R.string.docs_presence_viewing, nameOf(person.userId))
    var open by remember { mutableStateOf(false) }
    val ring = MaterialTheme.colorScheme.surface
    Box(modifier) {
        Row(
            Modifier.clickable(role = Role.Button) { open = true }.heightIn(min = 40.dp).padding(horizontal = 4.dp)
                .semantics(mergeDescendants = true) {
                    contentDescription = L10n.str(R.string.docs_presence_label) + "：" + people.joinToString(L10n.str(R.string.common_list_separator)) { line(it) }
                },
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy((-6).dp),
        ) {
            val shown = people.take(3)
            shown.forEach { person ->
                Box {
                    Box(Modifier.background(ring, CircleShape).padding(1.5.dp)) { Avatar(person.userId, nameOf(person.userId), size = 22.dp) }
                    if (person.state == WikiPresenceState.EDITING) {
                        Box(
                            Modifier.align(Alignment.BottomEnd).offset(x = 2.dp, y = 2.dp).size(12.dp)
                                .background(MaterialTheme.colorScheme.primary, CircleShape).border(1.dp, ring, CircleShape),
                            contentAlignment = Alignment.Center,
                        ) { Icon(Icons.Outlined.Edit, contentDescription = null, tint = MaterialTheme.colorScheme.onPrimary, modifier = Modifier.size(7.dp)) }
                    }
                }
            }
            if (people.size > shown.size) {
                Box(
                    Modifier.background(MaterialTheme.colorScheme.surfaceContainerHigh, CircleShape).border(1.5.dp, ring, CircleShape)
                        .padding(horizontal = 5.dp, vertical = 3.dp),
                ) { Text(stringResource(R.string.docs_presence_more, people.size - shown.size), style = MaterialTheme.typography.labelSmall, fontWeight = FontWeight.SemiBold) }
            }
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            people.forEach { person ->
                DropdownMenuItem(
                    text = { Text(line(person)) },
                    leadingIcon = { Avatar(person.userId, nameOf(person.userId), size = 20.dp) },
                    onClick = { open = false },
                )
            }
        }
    }
}
