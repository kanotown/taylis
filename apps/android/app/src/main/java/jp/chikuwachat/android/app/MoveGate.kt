package jp.chikuwachat.android.app

/**
 * M238 (Android, docs/MOBILE_UI.md §33.9 jump 1): a move that waits for the server — a reveal's context, a permalink's
 * message, a /c/ or /d/ link's lookup, a DM made for a person picked — lands only while it is still the newest thing
 * asked for. Each such move takes a ticket ([begin]); every later ticket, and every other move of the screen ([moved]:
 * MainScreen whenever its tabs change, a workspace switch), makes it stale ([current] false), and then it neither shows
 * its message nor moves the screen.
 *
 * Before, the answer landed whenever it came: the screen went back to a search hit, an activity row or a notification's
 * reply after the reader had gone elsewhere, the thread was pushed on whichever tab was showing by then, and of two
 * taps in a row the slower answer won (the desktop's §33.3 1. is the same rule: `messageFocus` counts there).
 */
class MoveGate {
    private var serial = 0

    /** A move that waits for the server starts: its ticket. */
    fun begin(): Int = ++serial

    /** The screen moved by other means: every move still waiting is stale. */
    fun moved() {
        serial++
    }

    /** Whether the move holding `ticket` is still the newest one (nothing moved since it began). */
    fun current(ticket: Int): Boolean = ticket == serial
}
