package jp.chikuwachat.android.ui

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.DriveFileMove
import androidx.compose.material.icons.outlined.AddReaction
import androidx.compose.material.icons.outlined.AddTask
import androidx.compose.material.icons.outlined.RateReview
import androidx.compose.material.icons.outlined.Alarm
import androidx.compose.material.icons.outlined.BookmarkBorder
import androidx.compose.material.icons.outlined.BookmarkRemove
import androidx.compose.material.icons.outlined.ChatBubbleOutline
import androidx.compose.material.icons.outlined.ContentCopy
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material.icons.outlined.Edit
import androidx.compose.material.icons.outlined.Flag
import androidx.compose.material.icons.outlined.Link
import androidx.compose.material.icons.outlined.LinkOff
import androidx.compose.material.icons.outlined.MarkEmailUnread
import androidx.compose.material.icons.outlined.People
import androidx.compose.material.icons.outlined.PhotoLibrary
import androidx.compose.material.icons.outlined.PushPin
import androidx.compose.material.icons.outlined.Share
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import jp.chikuwachat.android.platform.KeyValueStore
import jp.chikuwachat.android.sync.MessageState
import jp.chikuwachat.android.sync.Store
import kotlinx.coroutines.launch
import jp.chikuwachat.android.R
import androidx.compose.ui.res.stringResource
import jp.chikuwachat.android.L10n

val REACTION_PALETTE = listOf("👍", "❤️", "😂", "🎉", "👀", "✅")

/**
 * The sheet's six quick reactions: the ones I used last first, then REACTION_PALETTE (tester request, 2026-09-28; the
 * same rule as the web's quickReactions and iOS). Custom emoji I used stay in the picker: that row shows plain emoji.
 * The ones I chose in 自分 → 表示 may be custom emoji too (2026-10-13, apps/shared/quick-reactions.json).
 */
object QuickReactions {
    private const val KEY = "reactions.recent"
    private val custom = Regex("^:[^:\\s]+:$")

    fun read(store: KeyValueStore): List<String> = store.getString(KEY)?.split("\n")?.filter { it.isNotEmpty() } ?: emptyList()

    /**
     * Called when I add a reaction (not when I take one back) or put an emoji in the composer: this list and the
     * picker's 「よく使う」 ([FrequentEmoji], EMOJI.md §9.4; first, as it starts from this list when it has none).
     */
    fun remember(store: KeyValueStore, glyph: String) {
        FrequentEmoji.note(store, glyph)
        store.putString(KEY, (listOf(glyph) + read(store).filter { it != glyph }).take(16).joinToString("\n"))
    }

    fun pick(recent: List<String>, count: Int = 6): List<String> = (recent.filterNot { custom.matches(it) } + REACTION_PALETTE).distinct().take(count)

    /**
     * M50: the sheet's row. What I chose in 自分 → 表示 (UserMe.quick_reactions, the same on all my devices) is the row,
     * exactly those in that order; not chosen (null, or a server before M50), [pick] of this device's recent ones.
     * Since 2026-10-13 a chosen one may be a custom emoji's `:name:`: one `knows` says this workspace no longer has
     * (deleted) is skipped, and when none is left the row is as if nothing were chosen.
     */
    fun row(chosen: List<String>?, recent: List<String>, count: Int = COUNT, knows: (String) -> Boolean = { true }): List<String> =
        chosen?.let { shown(it, knows) }?.takeIf { it.isNotEmpty() }?.take(count) ?: pick(recent, count)

    /** The chosen ones that can be drawn: a custom emoji `knows` does not (deleted) is skipped. */
    fun shown(chosen: List<String>, knows: (String) -> Boolean = { true }): List<String> =
        chosen.filter { it.isNotEmpty() && (!custom.matches(it) || knows(it)) }.distinct()

    /** `knows` for [row] and [shown]: a plain emoji always, a custom `:name:` while `names` (Store.customEmoji's keys) has it. */
    fun knownIn(names: Set<String>): (String) -> Boolean = { glyph -> CustomEmoji.name(glyph)?.let { it in names } ?: !custom.matches(glyph) }

    /** The slots 自分 → 表示 edits. */
    const val COUNT = 6

    /** The widest a text emoji's pill is drawn in a quick reaction button; a longer label is scaled down to it. */
    const val PILL_MAX = 200f

    /**
     * 2026-10-14: the height (dp) a custom emoji `aspect` : 1 is drawn at in a quick reaction button whose emoji are
     * `height` high. A text emoji's pill keeps that height up to [PILL_MAX] wide and its button grows into a capsule
     * (drawn small enough for the circle it could not be read); an image stays inside the circle (`circle` wide).
     */
    fun glyphHeight(aspect: Float, isText: Boolean, height: Float, circle: Float): Float {
        val limit = if (isText) PILL_MAX else circle
        val natural = height * aspect
        return if (natural > limit) kotlin.math.floor(height * limit / natural) else height
    }

    /**
     * M50: slot `index` becomes `glyph`. The server takes each emoji once, so one already in another slot swaps places
     * with this slot's; an empty slot (past the end) adds it at the end, unless it is already there.
     */
    fun replace(current: List<String>, index: Int, glyph: String): List<String> {
        val at = current.indexOf(glyph)
        if (index !in current.indices) return if (at >= 0 || current.size >= COUNT) current else current + glyph
        if (at == index) return current
        return current.toMutableList().apply {
            if (at >= 0) this[at] = this[index]
            this[index] = glyph
        }
    }
}

/**
 * A message's actions, Slack-like (testers, 2026-09-28; the same sheet on iOS, MessageActions.swift): a long press opens
 * them from the bottom. Reactions first as big buttons, then reply, edit (author), copy, …, delete (author / admin) last.
 * An action that opens a dialog runs once the sheet is down.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MessageMenu(
    expanded: Boolean,
    canEdit: Boolean,
    canDelete: Boolean,
    onDismiss: () -> Unit,
    onReact: (String) -> Unit,
    onEdit: () -> Unit,
    onDelete: () -> Unit,
    onReply: (() -> Unit)? = null,
    onMarkUnread: (() -> Unit)? = null,
    pinned: Boolean = false,
    onPin: (() -> Unit)? = null,
    bookmarked: Boolean = false,
    onBookmark: (() -> Unit)? = null,
    onMoreReactions: (() -> Unit)? = null,
    onCopyLink: (() -> Unit)? = null,
    onRemind: (() -> Unit)? = null,
    /** M56 (TASKS.md §6): 「タスクにする」, after 「リマインド…」 (as on the web). */
    onMakeTask: (() -> Unit)? = null,
    /** L9 (REVIEWS.md §2.3): 「レビューを依頼」, next to 「タスクにする」. */
    onRequestReview: (() -> Unit)? = null,
    onShare: (() -> Unit)? = null,
    /** M104 (MODERATION.md §3): 「報告する」 on someone else's stored message, before 「削除」. */
    onReport: (() -> Unit)? = null,
    onCopyText: (() -> Unit)? = null,
    /** M27: 「リアクションした人」, offered when the message has reactions. */
    onShowReactors: (() -> Unit)? = null,
    /**
     * CF4 (docs/CHANNEL_FILES.md §12.1): 「ドライブで表示」 for each of its files in a drive (name, open); one file reads
     * 「ドライブで表示」, several 「ドライブで表示：名前」.
     */
    showInDrive: List<Pair<String, () -> Unit>> = emptyList(),
    /** AL4 (docs/ALBUMS.md §9): 「この投稿の写真をアルバムに」, for a message with photos or videos. */
    onAddToAlbum: (() -> Unit)? = null,
    /**
     * M185 (docs/LINK_PREVIEWS.md §4.3, §8 7.): 「プレビューを削除」 for each link card the sender (or an administrator) may
     * remove (its name, remove); one reads 「プレビューを削除」, several 「プレビューを削除：名前」. Right after 「編集」.
     */
    removePreviews: List<Pair<String, () -> Unit>> = emptyList(),
    reacted: Set<String> = emptySet(),
    quick: List<String> = REACTION_PALETTE,
    /** For a custom emoji among `quick` (2026-10-13): drawn as its image from the Store, loaded on demand. */
    store: Store? = null,
    onNeedEmojiImage: (jp.chikuwachat.android.api.CustomEmojiOut) -> Unit = {},
) {
    if (!expanded) return
    val version = store?.version?.collectAsState()?.value  // an image that lands while the sheet is up shows
    // Opens at its full height: half open cut off ピン留め and 削除 (testers, 2026-09-29).
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    val scope = rememberCoroutineScope()
    fun close(then: () -> Unit) {
        scope.launch { sheet.hide() }.invokeOnCompletion { onDismiss(); then() }
    }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = sheet) {
        // A text emoji's button is as wide as its pill (2026-10-14); a row too wide for the phone wraps.
        FlowRow(
            Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp),
            horizontalArrangement = Arrangement.SpaceEvenly,
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            quick.forEach { emoji ->
                Box(
                    Modifier.height(46.dp).widthIn(min = 46.dp).clip(CircleShape)
                        .background(if (emoji in reacted) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surfaceVariant)
                        .clickable { close { onReact(emoji) } }
                        .padding(horizontal = if (store != null && isTextEmoji(emoji, store)) 10.dp else 0.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    if (store != null) QuickReactionGlyph(emoji, store, onNeedEmojiImage, height = 26.dp, circle = 40.dp, textStyle = MaterialTheme.typography.titleLarge, version = version ?: 0)
                    else Text(emoji, style = MaterialTheme.typography.titleLarge)
                }
            }
            if (onMoreReactions != null) {
                Box(
                    Modifier.size(46.dp).clip(CircleShape).background(MaterialTheme.colorScheme.surfaceVariant).clickable { close(onMoreReactions) },
                    contentAlignment = Alignment.Center,
                ) { Icon(Icons.Outlined.AddReaction, contentDescription = stringResource(R.string.message_actions_more_reactions)) }
            }
        }
        Column(Modifier.fillMaxWidth().navigationBarsPadding().verticalScroll(rememberScrollState()).padding(top = 8.dp, bottom = 8.dp)) {
            @Composable
            fun item(label: String, icon: ImageVector, danger: Boolean = false, action: () -> Unit) {
                val color = if (danger) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface
                // M50: 48 dp rows (were 52: 14 dp above and below a 24 sp line), the touch target Material asks for.
                Row(
                    Modifier.fillMaxWidth().heightIn(min = TouchTarget.MIN).clickable { close(action) }.padding(horizontal = 24.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Icon(icon, contentDescription = null, tint = color, modifier = Modifier.size(22.dp))
                    Spacer(Modifier.width(18.dp))
                    Text(label, color = color, style = MaterialTheme.typography.bodyLarge)
                }
            }
            // 「リアクションした人」 right after the reactions, as on the web (M28c).
            if (onShowReactors != null) item(stringResource(R.string.common_people_who_reacted), Icons.Outlined.People, action = onShowReactors)
            if (onReply != null) item(stringResource(R.string.message_actions_reply_in_thread), Icons.Outlined.ChatBubbleOutline, action = onReply)
            if (canEdit) item(stringResource(R.string.common_edit), Icons.Outlined.Edit, action = onEdit)
            removePreviews.forEach { (name, remove) ->
                item(
                    if (removePreviews.size == 1) stringResource(R.string.link_cards_remove) else stringResource(R.string.link_cards_remove_named, name),
                    Icons.Outlined.LinkOff, action = remove,
                )
            }
            if (onCopyText != null) item(stringResource(R.string.message_actions_copy_text), Icons.Outlined.ContentCopy, action = onCopyText)
            showInDrive.forEach { (name, open) ->
                item(
                    if (showInDrive.size == 1) stringResource(R.string.drive_card_show_in_drive) else stringResource(R.string.channel_files_show_in_drive_named, name),
                    Icons.AutoMirrored.Outlined.DriveFileMove, action = open,
                )
            }
            if (onAddToAlbum != null) item(stringResource(R.string.album_add_from_post), Icons.Outlined.PhotoLibrary, action = onAddToAlbum)
            if (onBookmark != null) item(if (bookmarked) stringResource(R.string.message_actions_remove_from_saved) else stringResource(R.string.message_actions_save_for_later), if (bookmarked) Icons.Outlined.BookmarkRemove else Icons.Outlined.BookmarkBorder, action = onBookmark)
            if (onRemind != null) item(stringResource(R.string.message_actions_remind_me), Icons.Outlined.Alarm, action = onRemind)
            if (onMakeTask != null) item(stringResource(R.string.common_make_a_task), Icons.Outlined.AddTask, action = onMakeTask)
            if (onRequestReview != null) item(stringResource(R.string.common_request_review), Icons.Outlined.RateReview, action = onRequestReview)
            if (onMarkUnread != null) item(stringResource(R.string.message_actions_mark_unread_from_here), Icons.Outlined.MarkEmailUnread, action = onMarkUnread)
            if (onCopyLink != null) item(stringResource(R.string.message_actions_copy_link), Icons.Outlined.Link, action = onCopyLink)
            if (onShare != null) item(stringResource(R.string.message_actions_share_to_another_channel), Icons.Outlined.Share, action = onShare)
            if (onPin != null) item(if (pinned) stringResource(R.string.message_actions_unpin) else stringResource(R.string.message_actions_pin_to_channel), Icons.Outlined.PushPin, action = onPin)
            if (onReport != null) item(stringResource(R.string.common_report), Icons.Outlined.Flag, action = onReport)
            if (canDelete) item(stringResource(R.string.common_delete), Icons.Outlined.Delete, danger = true, action = onDelete)
        }
    }
}

/**
 * A reaction's emoji outside its chip (the activity's headline, who reacted): a custom one as its picture in a box of
 * its own from the start (`height` high, its aspect wide: a wide one or a text emoji's pill wider), blank until the image
 * comes, as on the chips (2026-10-05: the activity showed `:ckw-yay:` until then); a standard emoji, or a name this
 * workspace does not have, as text in `textStyle`.
 */
@Composable
fun ReactionEmoji(
    emoji: String,
    store: jp.chikuwachat.android.sync.Store,
    onNeedEmojiImage: (jp.chikuwachat.android.api.CustomEmojiOut) -> Unit,
    height: androidx.compose.ui.unit.Dp,
    textStyle: androidx.compose.ui.text.TextStyle,
    modifier: Modifier = Modifier,
    /** The Store's version, read so that an image landing in the Store redraws this emoji (strong skipping). */
    version: Int = 0,
) {
    val custom = remember(emoji, version) { CustomEmoji.name(emoji)?.let { store.customEmoji[it] } }
    if (custom == null) {
        Text(emoji, style = textStyle, maxLines = 1, modifier = modifier)
        return
    }
    val image = store.emojiImages[custom.id]
    // Asked once here; a failure is asked again by the controller (M193: after a wait, and when the connection comes back).
    if (image == null) LaunchedEffect(custom.id) { onNeedEmojiImage(custom) }
    val box = modifier.height(height).width(height * CustomEmoji.aspect(custom))
    if (image != null) EmojiImage(image, store.emojiAnimations[custom.id], contentDescription = custom.label ?: emoji, modifier = box)
    else Spacer(box)
}

/** A text emoji (its button grows with its pill, [QuickReactions.glyphHeight]). */
fun isTextEmoji(emoji: String, store: Store): Boolean = CustomEmoji.name(emoji)?.let { store.customEmoji[it] }?.isText == true

/**
 * One quick reaction (the long-press sheet, 自分 → 表示's slots): [ReactionEmoji] at `height`, a custom one at
 * [QuickReactions.glyphHeight] — a text emoji's pill as high as an emoji, an image inside the `circle`.
 */
@Composable
fun QuickReactionGlyph(
    emoji: String,
    store: Store,
    onNeedEmojiImage: (jp.chikuwachat.android.api.CustomEmojiOut) -> Unit,
    height: androidx.compose.ui.unit.Dp,
    circle: androidx.compose.ui.unit.Dp,
    textStyle: androidx.compose.ui.text.TextStyle,
    modifier: Modifier = Modifier,
    version: Int = 0,
) {
    val custom = remember(emoji, version) { CustomEmoji.name(emoji)?.let { store.customEmoji[it] } }
    val drawn = custom?.let { QuickReactions.glyphHeight(CustomEmoji.aspect(it), it.isText, height.value, circle.value).dp } ?: height
    ReactionEmoji(emoji, store, onNeedEmojiImage, height = drawn, textStyle = textStyle, modifier = modifier, version = version)
}

/**
 * Reaction chips under a message; tapping toggles my reaction. M25: a 「＋」 chip after them adds another one without
 * the long press (as on the web, Timeline.tsx). M27: a long press on a chip shows who reacted ([ReactorsDialog]).
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun ReactionChips(
    message: MessageState,
    store: Store,
    /** Null: the chips only show (a channel previewed before joining, SYNC_PROTOCOL.md §7.6.1). */
    onToggle: ((String) -> Unit)?,
    onNeedEmojiImage: ((jp.chikuwachat.android.api.CustomEmojiOut) -> Unit)? = null,
    /** The 「＋」 chip: the picker the sheet's 「その他のリアクション」 opens. Null = no chip. */
    onAdd: (() -> Unit)? = null,
    /** The Store's version: custom emoji images land in the Store, not in `message` (strong skipping). */
    version: Int = 0,
    /** M27: a long press on a chip; the caller opens 「リアクションした人」. */
    onShowReactors: (() -> Unit)? = null,
) {
    if (message.reactions.isEmpty()) return
    // Read on purpose (MessageBody): an unread parameter is left out of the skip check, and a custom emoji's image that
    // arrived after the first draw never showed.
    val me = remember(version) { store.me?.id }
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp), modifier = Modifier.padding(top = 4.dp)) {
        message.reactions.forEach { reaction ->
            val mine = me != null && me in reaction.userIds
            val shape = RoundedCornerShape(12.dp)
            val background = if (mine) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surfaceVariant
            val custom = CustomEmoji.name(reaction.emoji)?.let { store.customEmoji[it] }
            val image = custom?.let { store.emojiImages[it.id] }
            if (custom != null && image == null) onNeedEmojiImage?.invoke(custom)
            // M28c: a 48 dp touch target around the 26 dp chip (its look and the rows' spacing unchanged).
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .touchTarget { source ->
                        Modifier.combinedClickable(
                            interactionSource = source, indication = null,
                            enabled = onToggle != null || onShowReactors != null,
                            onLongClickLabel = L10n.str(R.string.common_people_who_reacted),
                            onLongClick = onShowReactors,
                            onClick = { onToggle?.invoke(reaction.emoji) },
                        )
                    }
                    .border(1.dp, if (mine) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outlineVariant, shape)
                    .background(background, shape)
                    .padding(horizontal = 8.dp, vertical = 3.dp),
            ) {
                if (custom != null) {
                    // The image's 16 dp from the start (2026-10-04): `:name:` until it came made the chip wider, and the
                    // chips could re-wrap and the row change height when it arrived.
                    // M100: a wide one (at most 3:1) or a text emoji's pill is wider, as high.
                    val box = Modifier.height(16.dp).width((16 * CustomEmoji.aspect(custom)).dp)
                    if (image != null) EmojiImage(image, store.emojiAnimations[custom.id], contentDescription = reaction.emoji, modifier = box)
                    else Spacer(box)
                    Text(" ${reaction.count}", style = MaterialTheme.typography.labelLarge)
                } else {
                    Text("${reaction.emoji} ${reaction.count}", style = MaterialTheme.typography.labelLarge)
                }
            }
        }
        if (onAdd != null) {
            val shape = RoundedCornerShape(12.dp)
            // As tall as a count chip (one labelLarge line + its padding) at any font scale.
            val lineHeight = MaterialTheme.typography.labelLarge.lineHeight.takeIf { it.isSp } ?: 20.sp
            Box(
                contentAlignment = Alignment.Center,
                modifier = Modifier
                    .touchTarget { source -> Modifier.clickable(interactionSource = source, indication = null, role = Role.Button, onClick = onAdd) }
                    .heightIn(min = with(LocalDensity.current) { lineHeight.toDp() } + 6.dp)
                    .border(1.dp, MaterialTheme.colorScheme.outlineVariant, shape)
                    .clip(shape)
                    .padding(horizontal = 8.dp),
            ) {
                Icon(Icons.Outlined.AddReaction, contentDescription = stringResource(R.string.message_actions_add_reaction), tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(16.dp))
            }
        }
    }
}

/**
 * 「メッセージを編集」. M186 (docs/CHANNEL_FILES.md §7.6): the message's files under the text ([EditFilesSection]): × takes
 * one off, 「ファイルを追加」 adds more; `onSave` gets the body and the `attachment_ids` (null when the files did not change).
 * A message of files only may be saved without text.
 *
 * M187: the composer's help with the text, nothing a send needs: under the field the `@` and `:` completions
 * ([Completions], read at the cursor: a word in the middle of the text completes too), then @, the emoji picker and 「Aa」
 * ([WritingTools]). [channelId] and [parentId] (a thread reply's parent) rank the people as the composer there does;
 * [version] is the Store's (a custom emoji's image, the members read for the ranking). The body goes back as typed
 * (`@name`, `:name:`): the caller encodes the mentions (Mentions.encode) as a send does.
 */
@Composable
fun EditMessageDialog(
    initial: String,
    files: EditFilesSession,
    controller: jp.chikuwachat.android.app.AppController,
    channelId: String,
    parentId: String?,
    version: Int,
    saving: Boolean = false,
    onDismiss: () -> Unit,
    onSave: (body: String, attachmentIds: List<String>?) -> Unit,
) {
    // Saveable (M28c): a rotation while editing kept the dialog but lost what was typed. The cursor starts at the end.
    var field by rememberSaveable(stateSaver = TextFieldValue.Saver) { mutableStateOf(TextFieldValue(initial, TextRange(initial.length))) }
    // Editing means typing: the keyboard is up as the dialog opens (testers, 2026-09-30).
    val focus = remember { FocusRequester() }
    LaunchedEffect(Unit) { focus.requestFocus() }
    var pickingEmoji by rememberSaveable { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.message_actions_edit_message)) },
        text = {
            val keyboard = LocalSoftwareKeyboardController.current
            /** Text put in by a completion or a tool: the field keeps (or takes back) the cursor and the keyboard. */
            fun edit(result: ComposerFormat.Result) {
                field = TextFieldValue(result.text, TextRange(result.start, result.end))
                runCatching { focus.requestFocus() }
                keyboard?.show()
            }
            // The picker's sheet is a window of its own, opened after this dialog's: it shows above it, and the pick goes
            // in at the field's cursor.
            if (pickingEmoji) EmojiPickerSheet(
                frequent = FrequentEmoji.read(controller.prefs), store = controller.store,
                onNeedImage = { controller.loadEmojiImage(it) }, onNeedPackTab = { controller.loadPackTab(it) },
                onDismiss = { pickingEmoji = false },
                onPick = { glyph ->
                    pickingEmoji = false
                    QuickReactions.remember(controller.prefs, glyph)
                    edit(ComposerText.insert(field.text, field.selection.start, field.selection.end, glyph))
                },
            )
            Column(Modifier.verticalScroll(rememberScrollState())) {
                OutlinedTextField(field, { field = it }, maxLines = 8, enabled = !saving, modifier = Modifier.fillMaxWidth().focusRequester(focus))
                val typed = if (saving) "" else Completions.typed(field.text, field.selection.start, field.selection.end)
                val hits = completionHits(controller, channelId, parentId, typed)
                val rowPadding = PaddingValues(top = 6.dp)
                EmojiCompletionRow(hits.emoji, controller, version, padding = rowPadding, onPick = { edit(Completions.emoji(field.text, field.selection.start, it.glyph)) })
                MentionCompletionRow(hits.mentions, padding = rowPadding, onPick = { edit(Completions.mention(field.text, field.selection.start, it.username)) })
                // The icon buttons' glyphs line up with the field's edge (their touch target reaches past it).
                Row(Modifier.offset(x = (-12).dp), verticalAlignment = Alignment.CenterVertically) {
                    WritingTools(
                        MaterialTheme.colorScheme.onSurfaceVariant, enabled = !saving,
                        onMention = { edit(ComposerText.mention(field.text, field.selection.start, field.selection.end)) },
                        onEmoji = { pickingEmoji = true },
                        onFormat = { format -> edit(format.apply(field.text, field.selection.start, field.selection.end)) },
                    )
                }
                EditFilesSection(files, controller, enabled = !saving)
            }
        },
        confirmButton = {
            TextButton(enabled = files.canSave(field.text, saving), onClick = { onSave(field.text.trim(), files.attachmentIds()) }) {
                Text(if (saving) stringResource(R.string.common_saving) else stringResource(R.string.common_save))
            }
        },
        dismissButton = { TextButton(enabled = !saving, onClick = onDismiss) { Text(stringResource(R.string.common_cancel)) } },
    )
}

/**
 * 「このメッセージを削除しますか？」. CF4 (docs/CHANNEL_FILES.md §7.3): with `drivePlan` (a message with files in the
 * channel's drive) it first asks the server what deleting would do to them; when some would go to the drive's trash a
 * checkbox 「ドライブの n 件のファイルもゴミ箱に移す」 (ticked: `auto`, unticked: `keep`), and a line for the ones that
 * changed since and stay. Unknown (offline, an older server): no checkbox, the server's `auto`.
 */
@Composable
fun ConfirmDeleteDialog(
    onDismiss: () -> Unit,
    onConfirm: (driveFiles: String?) -> Unit,
    drivePlan: (suspend () -> jp.chikuwachat.android.sync.ChannelFiles.DeletePlan?)? = null,
) {
    var plan by remember { mutableStateOf<jp.chikuwachat.android.sync.ChannelFiles.DeletePlan?>(null) }
    var checking by remember { mutableStateOf(drivePlan != null) }
    var ticked by rememberSaveable { mutableStateOf(true) }
    if (drivePlan != null) LaunchedEffect(Unit) {
        try { plan = drivePlan() } finally { checking = false }
    }
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.message_actions_delete_message)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(R.string.message_actions_deleted_messages_cant_be_restored))
                val held = plan
                when {
                    checking -> Text(stringResource(R.string.channel_files_delete_checking), style = MaterialTheme.typography.bodySmall, color = muted)
                    held != null && held.asks -> {
                        Row(
                            Modifier.fillMaxWidth().heightIn(min = TouchTarget.MIN).clickable(role = Role.Checkbox) { ticked = !ticked },
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            androidx.compose.material3.Checkbox(checked = ticked, onCheckedChange = null)
                            Spacer(Modifier.width(8.dp))
                            Text(L10n.plural(R.plurals.channel_files_delete_trash, held.trash, held.trash), style = MaterialTheme.typography.bodyMedium)
                        }
                        Text(stringResource(R.string.channel_files_delete_trash_note), style = MaterialTheme.typography.bodySmall, color = muted)
                        if (held.changed > 0) Text(L10n.plural(R.plurals.channel_files_delete_changed, held.changed, held.changed), style = MaterialTheme.typography.bodySmall, color = muted)
                    }
                    held != null && (held.changed > 0 || held.stay > 0) ->
                        Text(stringResource(R.string.channel_files_delete_stay), style = MaterialTheme.typography.bodySmall, color = muted)
                }
            }
        },
        confirmButton = {
            TextButton(enabled = !checking, onClick = { onConfirm(plan?.query(ticked)) }) { Text(stringResource(R.string.common_delete), color = MaterialTheme.colorScheme.error) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.common_cancel)) } },
    )
}
