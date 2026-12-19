<?php
/**
 * Taylis site gate (M255, docs/SITE_GATE.md).
 *
 * Every request to the site is sent here by the .htaccess next to this folder. The gate serves the
 * site's files itself: a site open to everyone (its owner said so in Taylis) to anyone, any other
 * file only to a browser that signed in with Taylis (the gate's cookie), to a browser that came
 * with one of the site's share links (M256; a cookie for that folder), or to Taylis' own feed
 * fetcher (its signed header). Nothing here talks to a database; the gate's key in config.php is
 * the one an administrator made in Taylis (管理 → 外部サイトの門番).
 *
 * PHP 7.4 or later, with no extensions beyond the usual (hash, json; curl if there is one).
 */

declare(strict_types=1);

const TG_COOKIE = 'taylis_gate';
const TG_NONCE_COOKIE = 'taylis_gate_nonce';
const TG_LINK_COOKIE = 'taylis_link';
const TG_LINK_PARAM = 'taylis_link';
const TG_FEED_SKEW = 300;
const TG_TICKET_SKEW = 30;
const TG_SESSION_MAX = 14 * 86400; // the longest sign-in Taylis offers (336 hours)
const TG_RETRY_SECONDS = 15;
const TG_FORCE_SECONDS = 5; // a share link made a moment ago: ask Taylis again, at most this often
const TG_BLOCKED = '/\.(php[0-9]?|phtml|phar|inc|htaccess|htpasswd|ini|log)$/i';
const TG_TYPES = [
    'html' => 'text/html; charset=utf-8', 'htm' => 'text/html; charset=utf-8',
    'css' => 'text/css; charset=utf-8', 'js' => 'text/javascript; charset=utf-8',
    'mjs' => 'text/javascript; charset=utf-8', 'json' => 'application/json',
    'map' => 'application/json', 'webmanifest' => 'application/manifest+json',
    'xml' => 'application/xml; charset=utf-8', 'rss' => 'application/rss+xml; charset=utf-8',
    'atom' => 'application/atom+xml; charset=utf-8', 'txt' => 'text/plain; charset=utf-8',
    'md' => 'text/plain; charset=utf-8', 'csv' => 'text/csv; charset=utf-8',
    'svg' => 'image/svg+xml', 'png' => 'image/png', 'jpg' => 'image/jpeg', 'jpeg' => 'image/jpeg',
    'gif' => 'image/gif', 'webp' => 'image/webp', 'avif' => 'image/avif', 'ico' => 'image/x-icon',
    'bmp' => 'image/bmp', 'pdf' => 'application/pdf', 'zip' => 'application/zip',
    'woff' => 'font/woff', 'woff2' => 'font/woff2', 'ttf' => 'font/ttf', 'otf' => 'font/otf',
    'eot' => 'application/vnd.ms-fontobject', 'wasm' => 'application/wasm',
    'mp4' => 'video/mp4', 'webm' => 'video/webm', 'mp3' => 'audio/mpeg', 'm4a' => 'audio/mp4',
    'ogg' => 'audio/ogg', 'wav' => 'audio/wav', 'bib' => 'text/plain; charset=utf-8',
];

tg_main(tg_config());

/** The settings in config.php, checked. */
function tg_config(): array
{
    $file = __DIR__ . '/config.php';
    $cfg = is_file($file) ? require $file : null;
    if (!is_array($cfg)) {
        tg_page(500, 'The gate is not set up', '門番の設定（config.php）がありません。');
    }
    foreach (['taylis_url', 'base_url', 'key'] as $name) {
        if (!isset($cfg[$name]) || !is_string($cfg[$name]) || $cfg[$name] === '') {
            tg_page(500, 'The gate is not set up', "config.php に {$name} がありません。");
        }
    }
    $cfg['taylis_url'] = rtrim($cfg['taylis_url'], '/');
    $cfg['base_url'] = rtrim($cfg['base_url'], '/');
    $cfg['root'] = isset($cfg['root']) ? rtrim((string) $cfg['root'], '/') : dirname(__DIR__);
    $cfg['cache_dir'] = isset($cfg['cache_dir']) ? rtrim((string) $cfg['cache_dir'], '/') : __DIR__ . '/cache';
    $cfg['config_ttl'] = isset($cfg['config_ttl']) ? max(10, (int) $cfg['config_ttl']) : 60;
    $cfg['root_public'] = !empty($cfg['root_public']);
    $cfg['base_path'] = rtrim((string) parse_url($cfg['base_url'], PHP_URL_PATH), '/');
    $cfg['host'] = strtolower((string) parse_url($cfg['base_url'], PHP_URL_HOST));
    $cfg['https'] = strncmp($cfg['base_url'], 'https://', 8) === 0;
    return $cfg;
}

function tg_main(array $cfg): void
{
    // The sites are static (the .htaccess refuses other methods before PHP; this is the second line).
    $method = (string) ($_SERVER['REQUEST_METHOD'] ?? 'GET');
    if ($method !== 'GET' && $method !== 'HEAD') {
        header('Allow: GET, HEAD');
        tg_page(405, 'Method not allowed', 'このサイトは読むことだけができます。');
    }
    $uri = (string) ($_SERVER['REQUEST_URI'] ?? '/');
    $rawPath = explode('?', $uri, 2)[0];
    if ($cfg['base_path'] !== '') {
        if ($rawPath !== $cfg['base_path'] && strncmp($rawPath, $cfg['base_path'] . '/', strlen($cfg['base_path']) + 1) !== 0) {
            tg_page(404, 'Not found', 'ページが見つかりません。');
        }
        $rawPath = (string) substr($rawPath, strlen($cfg['base_path']));
    }
    $path = rawurldecode($rawPath === '' ? '/' : $rawPath);
    if (preg_match('/[\x00-\x1f\x7f\\\\]/', $path)) {
        tg_page(400, 'Bad request', 'このアドレスは開けません。');
    }
    $segments = array_values(array_filter(explode('/', $path), 'strlen'));
    foreach ($segments as $segment) {
        if ($segment[0] === '.') {
            tg_page(404, 'Not found', 'ページが見つかりません。');
        }
    }
    if (($segments[0] ?? '') === '__taylis') {
        tg_own($cfg, $segments);
        return;
    }

    $requested = tg_area($cfg, $segments);
    $site = tg_site_config($cfg);
    [$link, $kept] = tg_split_query($uri);
    if ($link !== null) {
        // One leading slash: "//host/…" would be another site's address.
        $clean = $cfg['base_path'] . '/' . ltrim($rawPath, '/') . ($kept !== '' ? '?' . $kept : '');
        tg_follow_link($cfg, $site, $requested, $link, $clean);
        return;
    }
    $signedIn = tg_cookie_user($cfg) !== null || tg_feed_signed($cfg);
    if (!$signedIn && !tg_open($cfg, $site, $requested) && !tg_link_visit($cfg, $site, $requested)) {
        tg_sign_in($cfg, $uri);
        return;
    }

    $target = realpath($cfg['root'] . ($segments ? '/' . implode('/', $segments) : ''));
    $root = realpath($cfg['root']);
    if ($target === false || $root === false || ($target !== $root && strncmp($target, $root . '/', strlen($root) + 1) !== 0)) {
        tg_not_found($cfg, $segments);
    }
    // A link inside one site to another is judged by where it leads.
    $real = $target === $root ? [] : explode('/', substr($target, strlen($root) + 1));
    if (($real[0] ?? '') === '__taylis') {
        tg_not_found($cfg, $segments);
    }
    $area = tg_area($cfg, $real);
    if (!$signedIn && $area !== $requested && !tg_open($cfg, $site, $area) && !tg_link_visit($cfg, $site, $area)) {
        tg_sign_in($cfg, $uri);
        return;
    }
    if (is_dir($target)) {
        if (substr($rawPath, -1) !== '/') {
            $query = strpos($uri, '?') !== false ? substr($uri, strpos($uri, '?')) : '';
            header('Location: ' . $cfg['base_path'] . $rawPath . '/' . $query, true, 301);
            return;
        }
        $target .= '/index.html';
    }
    if (!is_file($target) || preg_match(TG_BLOCKED, $target)) {
        tg_not_found($cfg, $segments);
    }
    tg_send($target, $area === '' || !tg_open($cfg, $site, $area), 200);
}

/** '' for files at the top, else the site's folder (the first part of the address). */
function tg_area(array $cfg, array $segments): string
{
    if (!$segments) {
        return '';
    }
    if (count($segments) === 1 && !is_dir($cfg['root'] . '/' . $segments[0])) {
        return '';
    }
    return $segments[0];
}

function tg_open(array $cfg, array $site, string $area): bool
{
    if ($area === '') {
        return $cfg['root_public'];
    }
    return in_array($area, $site['public_folders'], true);
}

/** The gate's own addresses: the way back from Taylis, and signing out. */
function tg_own(array $cfg, array $segments): void
{
    $name = $segments[1] ?? '';
    if (count($segments) === 2 && $name === 'callback') {
        tg_callback($cfg);
        return;
    }
    if (count($segments) === 2 && $name === 'status') {
        tg_status($cfg);
    }
    if (count($segments) === 2 && $name === 'signout') {
        tg_set_cookie($cfg, TG_COOKIE, '', time() - 3600, $cfg['base_path'] . '/');
        tg_page(200, 'Signed out', 'サインアウトしました。', $cfg['base_url'] . '/', 'サイトへ戻る');
    }
    tg_page(404, 'Not found', 'ページが見つかりません。');
}

function tg_callback(array $cfg): void
{
    $payload = tg_verify($cfg['key'], 'ticket', (string) ($_GET['ticket'] ?? ''));
    $now = time();
    $return = is_array($payload) && is_string($payload['r'] ?? null) ? $payload['r'] : '';
    $returnOk = $return !== '' && tg_under($cfg, $return);
    $nonce = (string) ($_COOKIE[TG_NONCE_COOKIE] ?? '');
    $ok = is_array($payload)
        && ($payload['v'] ?? null) === 1
        && is_int($payload['exp'] ?? null) && $payload['exp'] + TG_TICKET_SKEW >= $now
        && $payload['exp'] - $now <= 600
        && is_string($payload['u'] ?? null) && $payload['u'] !== ''
        && is_string($payload['n'] ?? null) && $nonce !== '' && hash_equals($nonce, $payload['n'])
        && is_int($payload['s'] ?? null) && $payload['s'] >= 3600 && $payload['s'] <= TG_SESSION_MAX
        && $returnOk;
    if (!$ok) {
        tg_page(
            400,
            'Sign-in did not finish',
            'サインインを完了できませんでした。時間がたったか、別のタブで始めた可能性があります。',
            $returnOk ? $return : $cfg['base_url'] . '/',
            'もう一度開く'
        );
    }
    $expires = $now + $payload['s'];
    tg_set_cookie($cfg, TG_COOKIE, tg_sign($cfg['key'], 'cookie', ['u' => $payload['u'], 'exp' => $expires]), $expires, $cfg['base_path'] . '/');
    tg_set_cookie($cfg, TG_NONCE_COOKIE, '', $now - 3600, $cfg['base_path'] . '/__taylis/');
    header('Cache-Control: no-store');
    header('Location: ' . $return, true, 302);
}

/** Off to Taylis to sign in (a browser), or 401 (anything else). */
function tg_sign_in(array $cfg, string $uri): void
{
    $method = $_SERVER['REQUEST_METHOD'] ?? 'GET';
    $accept = (string) ($_SERVER['HTTP_ACCEPT'] ?? '');
    $browser = ($method === 'GET' || $method === 'HEAD') && stripos($accept, 'text/html') !== false;
    if (!$browser) {
        header('WWW-Authenticate: Taylis');
        tg_page(401, 'Sign in with Taylis', 'このページは Taylis にサインインした人だけが読めます。');
    }
    $nonce = (string) ($_COOKIE[TG_NONCE_COOKIE] ?? '');
    if (!preg_match('/^[A-Za-z0-9_-]{24,128}$/', $nonce)) {
        $nonce = tg_b64(random_bytes(18));
    }
    tg_set_cookie($cfg, TG_NONCE_COOKIE, $nonce, time() + 600, $cfg['base_path'] . '/__taylis/');
    $origin = (string) preg_replace('#^(https?://[^/]+).*$#', '$1', $cfg['base_url']);
    $return = $origin . $uri;
    header('Cache-Control: no-store');
    header('Location: ' . $cfg['taylis_url'] . '/site-gate?return=' . rawurlencode($return) . '&nonce=' . $nonce, true, 302);
}

/**
 * The share link in the address (the last `taylis_link=`, read here rather than from $_GET so that
 * no other spelling PHP folds into the same name can bring a browser back here), and the rest of
 * the query as it came.
 */
function tg_split_query(string $uri): array
{
    $at = strpos($uri, '?');
    if ($at === false) {
        return [null, ''];
    }
    $link = null;
    $kept = [];
    foreach (explode('&', substr($uri, $at + 1)) as $pair) {
        $parts = explode('=', $pair, 2);
        if (rawurldecode($parts[0]) === TG_LINK_PARAM) {
            $link = rawurldecode($parts[1] ?? '');
        } elseif ($pair !== '') {
            $kept[] = $pair;
        }
    }
    return [$link, implode('&', $kept)];
}

/**
 * A share link (M256): signed by Taylis for this folder, and still among the folder's links in
 * Taylis' answer. The visit is kept in a cookie for that folder only (until the sign-in length or
 * the link's end, whichever comes first), and the browser goes on to the address without the link.
 */
function tg_follow_link(array $cfg, array $site, string $area, string $token, string $clean): void
{
    $id = tg_link_id($cfg, $area, $token);
    if ($id !== null && !tg_link_live($site, $area, $id)) {
        $site = tg_site_config($cfg, true); // perhaps made a moment ago
    }
    if ($id === null || !tg_link_live($site, $area, $id)) {
        tg_page(
            403,
            'Link not valid',
            'この共有リンクは使えません。期限が切れたか、持ち主が止めました。Taylis のアカウントがあれば、サインインして読めます。',
            $clean,
            'Taylis でサインインして開く'
        );
    }
    $now = time();
    $expires = $now + $site['session_hours'] * 3600;
    $until = $site['links'][$area][$id];
    if (is_int($until) && $until < $expires) {
        $expires = $until;
    }
    tg_set_cookie($cfg, TG_LINK_COOKIE, tg_sign($cfg['key'], 'visit', ['f' => $area, 'i' => $id, 'exp' => $expires]), $expires, $cfg['base_path'] . '/' . $area);
    header('Cache-Control: no-store');
    header('Referrer-Policy: no-referrer');
    header('Location: ' . $clean, true, 302);
}

/** The link's id when Taylis signed it for this folder, else null. */
function tg_link_id(array $cfg, string $area, string $token): ?string
{
    $parts = explode('.', $token, 2);
    if ($area === '' || count($parts) !== 2 || !preg_match('/^[0-9a-f]{32}$/', $parts[0])) {
        return null;
    }
    return hash_equals(tg_mac($cfg['key'], 'link.' . $area . '.' . $parts[0]), $parts[1]) ? $parts[0] : null;
}

function tg_link_live(array $site, string $area, string $id): bool
{
    if (!isset($site['links'][$area]) || !array_key_exists($id, $site['links'][$area])) {
        return false;
    }
    $until = $site['links'][$area][$id];
    return $until === null || $until > time();
}

/** A browser that came with one of this folder's links, which still works. */
function tg_link_visit(array $cfg, array $site, string $area): bool
{
    if ($area === '') {
        return false;
    }
    $payload = tg_verify($cfg['key'], 'visit', (string) ($_COOKIE[TG_LINK_COOKIE] ?? ''));
    return is_array($payload)
        && ($payload['f'] ?? null) === $area
        && is_string($payload['i'] ?? null)
        && is_int($payload['exp'] ?? null) && $payload['exp'] >= time()
        && tg_link_live($site, $area, $payload['i']);
}

function tg_under(array $cfg, string $url): bool
{
    if (preg_match('/[\x00-\x20\x7f\\\\]/', $url)) {
        return false;
    }
    return $url === $cfg['base_url'] || strncmp($url, $cfg['base_url'] . '/', strlen($cfg['base_url']) + 1) === 0;
}

/** The signed-in person's id from the gate's cookie, or null. */
function tg_cookie_user(array $cfg): ?string
{
    $payload = tg_verify($cfg['key'], 'cookie', (string) ($_COOKIE[TG_COOKIE] ?? ''));
    if (!is_array($payload) || !is_int($payload['exp'] ?? null) || $payload['exp'] < time()) {
        return null;
    }
    return is_string($payload['u'] ?? null) ? $payload['u'] : null;
}

/** Taylis' feed fetcher: "<unix>.<sig>" over the gate's host, within a few minutes. */
function tg_feed_signed(array $cfg): bool
{
    $header = (string) ($_SERVER['HTTP_X_TAYLIS_GATE'] ?? '');
    $parts = explode('.', $header, 2);
    if (count($parts) !== 2 || !preg_match('/^[0-9]{1,12}$/', $parts[0]) || abs(time() - (int) $parts[0]) > TG_FEED_SKEW) {
        return false;
    }
    return hash_equals(tg_mac($cfg['key'], 'feed.' . $parts[0] . '.' . $cfg['host']), $parts[1]);
}

function tg_b64(string $raw): string
{
    return rtrim(strtr(base64_encode($raw), '+/', '-_'), '=');
}

function tg_unb64(string $text): string
{
    $decoded = base64_decode(strtr($text, '-_', '+/'), true);
    return $decoded === false ? '' : $decoded;
}

function tg_mac(string $key, string $message): string
{
    return tg_b64(hash_hmac('sha256', $message, $key, true));
}

function tg_sign(string $key, string $use, array $payload): string
{
    $body = tg_b64((string) json_encode($payload, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE));
    return $body . '.' . tg_mac($key, $use . '.' . $body);
}

/** The payload of a token signed for this use with the key, or null. */
function tg_verify(string $key, string $use, string $token): ?array
{
    $parts = explode('.', $token, 2);
    if (count($parts) !== 2 || $parts[0] === '' || !hash_equals(tg_mac($key, $use . '.' . $parts[0]), $parts[1])) {
        return null;
    }
    $value = json_decode(tg_unb64($parts[0]), true);
    return is_array($value) ? $value : null;
}

function tg_set_cookie(array $cfg, string $name, string $value, int $expires, string $path): void
{
    setcookie($name, $value, [
        'expires' => $expires,
        'path' => $path,
        'secure' => $cfg['https'],
        'httponly' => true,
        'samesite' => 'Lax',
    ]);
}

/**
 * The folders open to everyone and the share links, from Taylis (GET /api/v1/site-gate/config with
 * the key), kept in the cache folder for config_ttl seconds ($force: asks again unless it asked in
 * the last few seconds). When Taylis does not answer, the last answer stands; with none, every
 * folder is closed.
 */
function tg_site_config(array $cfg, bool $force = false): array
{
    $closed = ['enabled' => false, 'public_folders' => []];
    $file = $cfg['cache_dir'] . '/config.json';
    $cache = is_file($file) ? json_decode((string) @file_get_contents($file), true) : null;
    $cache = is_array($cache) ? $cache : [];
    $data = isset($cache['data']) && is_array($cache['data']) ? $cache['data'] + $closed : $closed;
    $now = time();
    $tried = $now - (int) ($cache['tried_at'] ?? 0);
    $recent = $now - (int) ($cache['fetched_at'] ?? 0) < $cfg['config_ttl'];
    if ($force ? $tried < TG_FORCE_SECONDS : ($recent || $tried < TG_RETRY_SECONDS)) {
        return tg_clean_config($data);
    }
    $fresh = tg_fetch_config($cfg)['data'];
    $next = ['tried_at' => $now, 'fetched_at' => (int) ($cache['fetched_at'] ?? 0), 'data' => $data];
    if ($fresh !== null) {
        $next['fetched_at'] = $now;
        $next['data'] = $fresh;
        $data = $fresh;
    }
    if (!is_dir($cfg['cache_dir'])) {
        @mkdir($cfg['cache_dir'], 0700, true);
    }
    $temp = $file . '.' . getmypid() . '.tmp';
    if (@file_put_contents($temp, (string) json_encode($next)) !== false) {
        @rename($temp, $file);
    }
    return tg_clean_config($data);
}

function tg_clean_config(array $data): array
{
    $folders = [];
    foreach ((array) ($data['public_folders'] ?? []) as $folder) {
        if (is_string($folder)) {
            $folders[] = $folder;
        }
    }
    $links = [];
    // (PHP turns a folder named like a number into an integer key; it is still that folder.)
    foreach ((array) ($data['links'] ?? []) as $folder => $ids) {
        foreach ((array) $ids as $id => $until) {
            if (preg_match('/^[0-9a-f]{32}$/', (string) $id) && ($until === null || is_int($until))) {
                $links[(string) $folder][(string) $id] = $until;
            }
        }
    }
    $hours = $data['session_hours'] ?? 24;
    return [
        'enabled' => ($data['enabled'] ?? false) === true,
        'public_folders' => $folders,
        'links' => $links,
        'session_hours' => is_int($hours) && $hours >= 1 && $hours <= TG_SESSION_MAX / 3600 ? $hours : 24,
    ];
}

/** For setting up: whether Taylis answers with this key (asks now; names no folder). */
function tg_status(array $cfg): void
{
    $answer = tg_fetch_config($cfg);
    $status = $answer['status'];
    if ($answer['data'] !== null) {
        $clean = tg_clean_config($answer['data']);
        $count = count($clean['public_folders']);
        $links = array_sum(array_map('count', $clean['links']));
        $on = $clean['enabled'] ? 'オン' : 'オフ';
        tg_page(200, 'The gate works', "Taylis とつながっています。門番は Taylis で{$on}、外部に公開しているサイトは {$count} 件、使える共有リンクは {$links} 本です。");
    }
    $why = $status === 401 ? '鍵が違います（Taylis で作った鍵を config.php に貼り直してください）'
        : ($status === 0 ? 'Taylis に接続できません（taylis_url を確かめてください）' : "Taylis が HTTP {$status} を返しました");
    tg_page(502, 'The gate cannot reach Taylis', $why);
}

/** Taylis' answer: the HTTP status (0: no answer) and the configuration when it is one. */
function tg_fetch_config(array $cfg): array
{
    $url = $cfg['taylis_url'] . '/api/v1/site-gate/config';
    $headers = ['Authorization: Bearer ' . $cfg['key'], 'Accept: application/json'];
    $status = 0;
    $body = false;
    if (function_exists('curl_init')) {
        $curl = curl_init($url);
        curl_setopt_array($curl, [
            CURLOPT_RETURNTRANSFER => true,
            CURLOPT_HTTPHEADER => $headers,
            CURLOPT_CONNECTTIMEOUT => 3,
            CURLOPT_TIMEOUT => 5,
            CURLOPT_FOLLOWLOCATION => false,
        ]);
        $body = curl_exec($curl);
        $status = (int) curl_getinfo($curl, CURLINFO_RESPONSE_CODE);
        curl_close($curl);
    } else {
        $context = stream_context_create(['http' => [
            'header' => implode("\r\n", $headers),
            'timeout' => 5,
            'ignore_errors' => true,
            'follow_location' => 0,
        ]]);
        $body = @file_get_contents($url, false, $context);
        $line = isset($http_response_header[0]) ? (string) $http_response_header[0] : '';
        $status = preg_match('#^HTTP/\S+\s+(\d{3})#', $line, $m) ? (int) $m[1] : 0;
    }
    if ($status !== 200 || !is_string($body)) {
        return ['status' => $status, 'data' => null];
    }
    $value = json_decode($body, true);
    $ok = is_array($value) && isset($value['public_folders']) && is_array($value['public_folders']);
    return ['status' => $status, 'data' => $ok ? $value : null];
}

function tg_not_found(array $cfg, array $segments): void
{
    // A site's own 404.html (Hugo makes one) when the folder has it.
    if ($segments && is_dir($cfg['root'] . '/' . $segments[0])) {
        $page = realpath($cfg['root'] . '/' . $segments[0] . '/404.html');
        $root = realpath($cfg['root']);
        if ($page !== false && $root !== false && strncmp($page, $root . '/', strlen($root) + 1) === 0 && is_file($page)) {
            tg_send($page, true, 404);
            exit;
        }
    }
    tg_page(404, 'Not found', 'ページが見つかりません。');
}

function tg_send(string $file, bool $private, int $status): void
{
    $size = (int) filesize($file);
    $mtime = (int) filemtime($file);
    $etag = '"' . dechex($size) . '-' . dechex($mtime) . '"';
    $ext = strtolower(pathinfo($file, PATHINFO_EXTENSION));
    http_response_code($status);
    header('Content-Type: ' . (TG_TYPES[$ext] ?? 'application/octet-stream'));
    header('X-Content-Type-Options: nosniff');
    header('Cache-Control: ' . ($private ? 'private, no-cache' : 'public, no-cache'));
    if ($status === 200) {
        header('ETag: ' . $etag);
        header('Last-Modified: ' . gmdate('D, d M Y H:i:s', $mtime) . ' GMT');
        $match = (string) ($_SERVER['HTTP_IF_NONE_MATCH'] ?? '');
        $since = (string) ($_SERVER['HTTP_IF_MODIFIED_SINCE'] ?? '');
        if (($match !== '' && trim($match) === $etag) || ($match === '' && $since !== '' && strtotime($since) >= $mtime)) {
            http_response_code(304);
            return;
        }
    }
    header('Content-Length: ' . $size);
    if (($_SERVER['REQUEST_METHOD'] ?? 'GET') !== 'HEAD') {
        readfile($file);
    }
}

/** A small page of the gate's own, and the end of the request. */
function tg_page(int $status, string $title, string $message, ?string $link = null, ?string $label = null): void
{
    http_response_code($status);
    header('Content-Type: text/html; charset=utf-8');
    header('Cache-Control: no-store');
    header('X-Content-Type-Options: nosniff');
    $h = static function (string $text): string {
        return htmlspecialchars($text, ENT_QUOTES, 'UTF-8');
    };
    $anchor = $link !== null ? '<p><a href="' . $h($link) . '">' . $h((string) $label) . '</a></p>' : '';
    echo '<!doctype html><html lang="ja"><head><meta charset="utf-8">'
        . '<meta name="viewport" content="width=device-width, initial-scale=1">'
        . '<meta name="robots" content="noindex"><title>' . $h($title) . '</title>'
        . '<style>body{font-family:system-ui,sans-serif;max-width:32rem;margin:15vh auto;padding:0 1.5rem;color:#222;line-height:1.7}'
        . 'small{color:#777}a{color:#2563eb}</style></head><body>'
        . '<p>' . $h($message) . '</p><p><small>' . $h($title) . '</small></p>' . $anchor
        . '</body></html>';
    exit;
}
