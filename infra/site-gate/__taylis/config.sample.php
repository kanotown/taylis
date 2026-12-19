<?php
// Copy to config.php in this folder and fill in (docs/SITE_GATE.md §8). Keep the key secret:
// it is the one 管理 → 外部サイトの門番 → 鍵を作る showed, and anyone with it can let anyone in.
return [
    // The Taylis web address people sign in at (no trailing slash).
    'taylis_url' => 'https://taylis.example.org',
    // This site's address, exactly as in Taylis' 門番のアドレス.
    'base_url' => 'https://sites.example.org',
    'key' => 'paste-the-43-character-key-here',
    // Files at the top of the site (not in a folder) open to everyone (default: sign-in needed).
    'root_public' => false,
    // Seconds the list of open sites is kept before asking Taylis again.
    'config_ttl' => 60,
];
