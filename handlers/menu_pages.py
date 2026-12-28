"""Premium font-themed inline menu definitions for MuichiroXMusic."""

MENU_PAGES: dict[str, dict] = {
    'help_menu': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
    📚 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 • 𝐇𝐞𝐥𝐩 𝐌𝐞𝐧𝐮</b>
╰━━━━━━━━━━━━━━━━━━━━╯

<blockquote>
🎵 <b>𝐌𝐮𝐬𝐢𝐜 &amp; 𝐀𝐮𝐭𝐨𝐏𝐥𝐚𝐲</b>
<i>VC • Queue • Loop • AutoPlay • Favs</i>

🛡️ <b>𝐆𝐂 𝐌𝐚𝐧𝐚𝐠𝐞𝐦𝐞𝐧𝐭</b>
<i>Moderation • Zombies • Admin • Welcome</i>

🛠️ <b>𝐔𝐭𝐢𝐥𝐢𝐭𝐲 &amp; 𝐀𝐈</b>
<i>Fonts • AI Chat • Solver • Tools</i>

🎮 <b>𝐆𝐚𝐦𝐞𝐬 &amp; 𝐇𝐮𝐧𝐭</b>
<i>UNO • TTT • RPS • Connect 4 • Slayer Hunt</i>

👑 <b>𝐎𝐰𝐧𝐞𝐫 𝐂𝐨𝐧𝐭𝐫𝐨𝐥</b>
<i>Live Control Room • RAM • Broadcast</i>
</blockquote>

━━━━━━━━━━━━━━━━━━━━
✨ <i>Select a category below to explore every command.</i>
""",
        'buttons': [
            [
                {'text': '🎵 𝐌𝐮𝐬𝐢𝐜', 'callback_data': 'help_music', 'style': 'success'},
                {'text': '🛡️ 𝐆𝐂 𝐌𝐚𝐧𝐚𝐠𝐞𝐦𝐞𝐧𝐭', 'callback_data': 'help_gc', 'style': 'primary'},
            ],
            [
                {'text': '🛠️ 𝐔𝐭𝐢𝐥𝐢𝐭𝐲 & 𝐀𝐈', 'callback_data': 'help_utility', 'style': 'primary'},
                {'text': '🎮 𝐆𝐚𝐦𝐞𝐬', 'callback_data': 'help_utility_games', 'style': 'primary'},
            ],
            [
                {'text': '👑 𝐎𝐰𝐧𝐞𝐫 𝐂𝐨𝐧𝐭𝐫𝐨𝐥', 'callback_data': 'help_owner', 'style': 'primary'},
            ],
            [
                {'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'main_menu', 'style': 'danger'},
            ],
        ],
    },
    'help_music': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          🎵 <b>𝐌𝐮𝐬𝐢𝐜</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🎧 <b>𝐏𝐥𝐚𝐲𝐛𝐚𝐜𝐤 &amp; 𝐒𝐭𝐫𝐞𝐚𝐦</b>
• <code>/play &lt;song&gt;</code> — Play or queue audio in VC
• <code>/audio &lt;song&gt;</code> — Download track as audio file
• <code>/video &lt;query&gt;</code> — Download video via Annie
• <code>/vplay &lt;query&gt;</code> — Play video in group VC
• <code>/now</code> — Show current playing track
• <code>/queue</code> — View queued songs

🎛️ <b>𝐂𝐨𝐧𝐭𝐫𝐨𝐥𝐬 &amp; 𝐀𝐮𝐭𝐨𝐏𝐥𝐚𝐲</b>
• <code>/pause</code> • <code>/resume</code> — Pause / resume VC
• <code>/skip</code> • <code>/stop</code> — Skip or stop &amp; clear queue
• <code>/loop [n|off]</code> — Loop current track
• <code>/autoplay [on|off]</code> — Auto-play similar songs

💗 <b>𝐅𝐚𝐯𝐨𝐮𝐫𝐢𝐭𝐞𝐬</b>
• <code>/fav</code> — View saved favourite songs
• <code>/playfav &lt;all|number&gt;</code> — Play favourites
• <code>/delfav &lt;number&gt;</code> — Remove a favourite

━━━━━━━━━━━━━━━━━━━━
🎛️ <i>Live tracker • AutoPlay • Inline Controls</i>
""",
        'buttons': [
            [
                {'text': '▶️ 𝐏𝐥𝐚𝐲', 'callback_data': 'help_music_play', 'style': 'success'},
                {'text': '🔁 𝐀𝐮𝐭𝐨𝐏𝐥𝐚𝐲', 'callback_data': 'help_music_autoplay', 'style': 'primary'},
            ],
            [
                {'text': '🎛️ 𝐏𝐥𝐚𝐲𝐞𝐫', 'callback_data': 'help_music_player', 'style': 'primary'},
                {'text': '📋 𝐐𝐮𝐞𝐮𝐞', 'callback_data': 'help_music_queue', 'style': 'primary'},
            ],
            [
                {'text': '⏯️ 𝐂𝐨𝐧𝐭𝐫𝐨𝐥𝐬', 'callback_data': 'help_music_controls', 'style': 'primary'},
            ],
            [
                {'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_menu', 'style': 'danger'},
            ],
        ],
    },
    'help_music_play': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
         ▶️ <b>𝐏𝐥𝐚𝐲</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/play &lt;song name or link&gt;</code> — Voice chat audio
• <code>/vplay &lt;video name or link&gt;</code> — Voice chat video
• <code>/audio &lt;song name&gt;</code> — Send MP3 audio file
• <code>/video &lt;video name&gt;</code> — Send MP4 video file

💡 Add another song while one plays to build a queue.
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_music', 'style': 'danger'}],
        ],
    },
    'help_music_autoplay': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
       🔁 <b>𝐒𝐦𝐚𝐫𝐭 𝐀𝐮𝐭𝐨𝐏𝐥𝐚𝐲</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/autoplay</code> — Toggle AutoPlay ON / OFF
• <code>/autoplay on</code> — Enable similar-song radio
• <code>/autoplay off</code> — Stop when queue finishes

<blockquote>
✨ When the queue ends, Muichiro automatically
detects the last track's mood, language &amp; artist
and plays a fresh, similar non-repeated track!
</blockquote>

💡 You can also toggle it directly on the
<b>Now Playing</b> inline button.
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_music', 'style': 'danger'}],
        ],
    },
    'help_music_player': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
        🎛️ <b>𝐏𝐥𝐚𝐲𝐞𝐫</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🎧 Interactive <b>Now Playing</b> card:

⏹️ Stop  ⏪ -10s  ⏸️ Pause  +10s ⏩  📋 Queue
♡ Fav   🔁 AutoPlay ON/OFF
📈 Live progress tracker on buttons

✨ Each new track renders a fresh Muichiro mist card.
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_music', 'style': 'danger'}],
        ],
    },
    'help_music_queue': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          📋 <b>𝐐𝐮𝐞𝐮𝐞</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/queue</code> — View queued tracks (up to 20)
• <code>/now</code> — Show current track details
• <code>/loop</code> — Toggle infinite loop
• <code>/loop 3</code> — Repeat current track 3 times
• <code>/loop off</code> — Disable loop

⚡ Queue advances automatically when a song finishes.
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_music', 'style': 'danger'}],
        ],
    },
    'help_music_controls': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
        ⏯️ <b>𝐂𝐨𝐧𝐭𝐫𝐨𝐥𝐬</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/pause</code> — Pause voice chat playback
• <code>/resume</code> — Resume playback
• <code>/skip</code> — Skip to the next song
• <code>/stop</code> — Stop playback &amp; clear queue
• <code>/fav</code> • <code>/playfav</code> • <code>/delfav</code> — Manage favourites

🔐 <i>Playback controls are Admin Only in groups.</i>
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_music', 'style': 'danger'}],
        ],
    },
    'help_gc': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
      🛡️ <b>𝐆𝐂 𝐌𝐚𝐧𝐚𝐠𝐞𝐦𝐞𝐧𝐭</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🔨 <b>𝐌𝐨𝐝𝐞𝐫𝐚𝐭𝐢𝐨𝐧</b> — Ban, Mute, Unban, Unmute
👮 <b>𝐀𝐝𝐦𝐢𝐧 𝐓𝐨𝐨𝐥𝐬</b> — Promote, Demote, TagAll
🧟 <b>𝐙𝐨𝐦𝐛𝐢𝐞 𝐂𝐥𝐞𝐚𝐧𝐞𝐫</b> — Remove deleted accounts
👋 <b>𝐖𝐞𝐥𝐜𝐨𝐦𝐞</b> — Custom welcome cards &amp; toggle

━━━━━━━━━━━━━━━━━━━━
✨ <i>Select a section below.</i>
""",
        'buttons': [
            [
                {'text': '🔨 𝐌𝐨𝐝𝐞𝐫𝐚𝐭𝐢𝐨𝐧', 'callback_data': 'help_gc_moderation', 'style': 'primary'},
                {'text': '🧟 𝐙𝐨𝐦𝐛𝐢𝐞𝐬', 'callback_data': 'help_gc_zombies', 'style': 'success'},
            ],
            [
                {'text': '👮 𝐀𝐝𝐦𝐢𝐧 𝐓𝐨𝐨𝐥𝐬', 'callback_data': 'help_gc_admin', 'style': 'primary'},
                {'text': '👋 𝐖𝐞𝐥𝐜𝐨𝐦𝐞', 'callback_data': 'help_gc_welcome', 'style': 'primary'},
            ],
            [
                {'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_menu', 'style': 'danger'},
            ],
        ],
    },
    'help_gc_moderation': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
        🔨 <b>𝐌𝐨𝐝𝐞𝐫𝐚𝐭𝐢𝐨𝐧</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/ban</code> — Ban a member
• <code>/unban</code> — Remove a member's ban
• <code>/mute</code> — Mute a member
• <code>/unmute</code> — Unmute a member

━━━━━━━━━━━━━━━━━━━━
🔐 <b>Admins Only</b> • Works via reply, ID or @username
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_gc', 'style': 'danger'}],
        ],
    },
    'help_gc_zombies': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
      🧟 <b>𝐙𝐨𝐦𝐛𝐢𝐞 𝐂𝐥𝐞𝐚𝐧𝐞𝐫</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/zombies</code> — Scan &amp; remove deleted accounts

<blockquote>
Scans your group for deleted (zombie) accounts,
shows the exact count, and asks for admin
confirmation before safely removing them in batches.
</blockquote>

🔐 <b>Admins Only</b> • Requires ban permission
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_gc', 'style': 'danger'}],
        ],
    },
    'help_gc_admin': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
        👮 <b>𝐀𝐝𝐦𝐢𝐧 𝐓𝐨𝐨𝐥𝐬</b>
╰━━━━━━━━━━━━━━━━━━━━╯

⭐ <b>Admin Management</b>
• <code>/promote</code> — Promote a member
• <code>/demote</code> — Remove admin rights
• <code>/admins</code> — View group admins

📢 <b>Mass Mention</b>
• <code>/tagall</code> — Mention group members
• <code>/stoptag</code> — Stop an active tagall

━━━━━━━━━━━━━━━━━━━━
🔐 <b>Admins Only</b>
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_gc', 'style': 'danger'}],
        ],
    },
    'help_gc_welcome': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
       👋 <b>𝐖𝐞𝐥𝐜𝐨𝐦𝐞 𝐒𝐲𝐬𝐭𝐞𝐦</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/welcome</code> — View ON/OFF status &amp; live preview
• <code>/welcome on|off</code> — Enable or disable welcomes
• <code>/welcome reset</code> — Restore default card &amp; text
• <code>/setwelcome</code> — Reply to text, photo, video or GIF

<blockquote>
<b>Variables:</b>
<code>{mention}</code> • <code>{first}</code> • <code>{last}</code>
<code>{fullname}</code> • <code>{username}</code> • <code>{user_id}</code>
<code>{group}</code> • <code>{count}</code>
</blockquote>

✨ Default welcomes send a personalized Muichiro card!
🔐 <b>Admins Only</b>
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_gc', 'style': 'danger'}],
        ],
    },
    'help_utility': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
      🛠️ <b>𝐔𝐭𝐢𝐥𝐢𝐭𝐲 &amp; 𝐀𝐈 𝐓𝐨𝐨𝐥𝐬</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🎨 <b>Font Studio</b> • 💬 <b>AI Chat</b>
🌐 <b>Translate</b> • 🧠 <b>Solver</b>
⚡ <b>Info Tools</b> • 🔐 <b>Mystery</b>
🎖️ <b>Awards</b> • ⚔️ <b>Demon Slayer Hunt</b>

━━━━━━━━━━━━━━━━━━━━
✨ <i>Select a section below.</i>
""",
        'buttons': [
            [
                {'text': '🎨 𝐅𝐨𝐧𝐭𝐬', 'callback_data': 'help_utility_fonts', 'style': 'success'},
                {'text': '💬 𝐀𝐈 𝐂𝐡𝐚𝐭', 'callback_data': 'help_utility_chat', 'style': 'primary'},
            ],
            [
                {'text': '🌐 𝐓𝐫𝐚𝐧𝐬𝐥𝐚𝐭𝐞', 'callback_data': 'help_utility_translate', 'style': 'primary'},
                {'text': '🧠 𝐒𝐨𝐥𝐯𝐞𝐫', 'callback_data': 'help_utility_solver', 'style': 'primary'},
            ],
            [
                {'text': '⚡ 𝐓𝐨𝐨𝐥𝐬 & 𝐈𝐧𝐟𝐨', 'callback_data': 'help_utility_tools', 'style': 'primary'},
                {'text': '🔐 𝐌𝐲𝐬𝐭𝐞𝐫𝐲', 'callback_data': 'help_utility_mystery', 'style': 'primary'},
            ],
            [
                {'text': '🎖️ 𝐀𝐰𝐚𝐫𝐝𝐬', 'callback_data': 'help_utility_awards', 'style': 'primary'},
                {'text': '⚔️ 𝐒𝐥𝐚𝐲𝐞𝐫 𝐇𝐮𝐧𝐭', 'callback_data': 'help_utility_hunt', 'style': 'primary'},
            ],
            [
                {'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_menu', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_fonts': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
        🎨 <b>𝐅𝐨𝐧𝐭 𝐒𝐭𝐮𝐝𝐢𝐨</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/font &lt;text&gt;</code> — Convert text to 30+ styles
• <code>/fonts</code> — Reply to a message to stylize it

<blockquote>
Includes Typewriter, Outline, Serif, Script,
Small Caps, Gothic, Circles, Squares, Manga,
Clouds, Frozen, Upside Down &amp; more!
</blockquote>

✨ <i>Tap any style button, then tap text to copy.</i>
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility', 'style': 'danger'}],
        ],
    },
    'help_utility_tools': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
      ⚡ <b>𝐓𝐨𝐨𝐥𝐬 &amp; 𝐈𝐧𝐟𝐨</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/ping</code> — Latency, uptime &amp; RAM status
• <code>/time</code> — Live IST &amp; UTC clock
• <code>/id</code> • <code>/userid</code> — User identity card
• <code>/weather &lt;city&gt;</code> — Live weather report

━━━━━━━━━━━━━━━━━━━━
🌍 <i>Fast • Clean • Mist-styled</i>
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility', 'style': 'danger'}],
        ],
    },
    'help_utility_hunt': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
   ⚔️ <b>𝐃𝐞𝐦𝐨𝐧 𝐒𝐥𝐚𝐲𝐞𝐫 𝐌𝐲𝐬𝐭𝐞𝐫𝐲 𝐇𝐮𝐧𝐭</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🌙 <b>Hunt • Guess • Earn • Collect</b>

• <code>/g &lt;name&gt;</code> — Guess the hidden Demon Slayer
• <code>/balance</code> — Check Slayer Points
• <code>/profile</code> — View rank, streaks &amp; badge
• <code>/top5</code> — Global Top 5 Slayers
• <code>/huntstats</code> — Group hunt stats
• <code>/store</code> • <code>/buy &lt;id&gt;</code> — Slayer Store
• <code>/inventory</code> • <code>/equipbadge &lt;id&gt;</code> — Collection

━━━━━━━━━━━━━━━━━━━━
✨ <i>Select a section below.</i>
""",
        'buttons': [
            [
                {'text': '⚔️ 𝐇𝐮𝐧𝐭', 'callback_data': 'help_utility_hunt_commands', 'style': 'primary'},
                {'text': '🏪 𝐒𝐭𝐨𝐫𝐞', 'callback_data': 'help_utility_hunt_store', 'style': 'primary'},
            ],
            [
                {'text': '👤 𝐏𝐫𝐨𝐟𝐢𝐥𝐞', 'callback_data': 'help_utility_hunt_profile', 'style': 'primary'},
                {'text': '🎒 𝐈𝐧𝐯𝐞𝐧𝐭𝐨𝐫𝐲', 'callback_data': 'help_utility_hunt_inventory', 'style': 'primary'},
            ],
            [
                {'text': '🏆 𝐑𝐚𝐧𝐤𝐢𝐧𝐠', 'callback_data': 'help_utility_hunt_ranking', 'style': 'primary'},
                {'text': '🏅 𝐀𝐜𝐡𝐢𝐞𝐯𝐞𝐦𝐞𝐧𝐭𝐬', 'callback_data': 'help_utility_hunt_achievements', 'style': 'primary'},
            ],
            [
                {'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_hunt_commands': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
       ⚔️ <b>𝐇𝐮𝐧𝐭 𝐂𝐨𝐦𝐦𝐚𝐧𝐝𝐬</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/g &lt;name&gt;</code> — Guess the hidden Slayer
• <code>/balance</code> — Check Slayer Points &amp; progress
• <code>/profile</code> — View Slayer Profile &amp; badge
• <code>/top5</code> — Global Top 5 Slayers
• <code>/huntstats</code> — Group hunt statistics

🔥 <i>Hunt faster. Guess smarter. Rise higher.</i>
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_hunt', 'style': 'danger'}],
        ],
    },
    'help_utility_hunt_store': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          🏪 <b>𝐒𝐥𝐚𝐲𝐞𝐫 𝐒𝐭𝐨𝐫𝐞</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/store</code> — Browse Slayer Store items
• <code>/buy &lt;item id&gt;</code> — Purchase an item
• <code>/inventory</code> — View collected items
• <code>/equipbadge &lt;item id&gt;</code> — Equip a badge

💎 <i>Earn points. Build your collection.</i>
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_hunt', 'style': 'danger'}],
        ],
    },
    'help_utility_hunt_profile': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          👤 <b>𝐒𝐥𝐚𝐲𝐞𝐫 𝐏𝐫𝐨𝐟𝐢𝐥𝐞</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/profile</code> — Points, Rank, Hunts Won,
  Total Guesses, Win Streak, Best Streak &amp; Badge

✨ <i>Build your Slayer legacy.</i>
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_hunt', 'style': 'danger'}],
        ],
    },
    'help_utility_hunt_inventory': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          🎒 <b>𝐈𝐧𝐯𝐞𝐧𝐭𝐨𝐫𝐲</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/inventory</code> — View collected badges &amp; items
• <code>/equipbadge &lt;item id&gt;</code> — Equip a badge

✨ <i>Collect them all.</i>
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_hunt', 'style': 'danger'}],
        ],
    },
    'help_utility_hunt_ranking': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          🏆 <b>𝐒𝐥𝐚𝐲𝐞𝐫 𝐑𝐚𝐧𝐤𝐢𝐧𝐠</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/top5</code> — View the Global Top 5 Slayers

👑 <i>Only the strongest reach the top.</i>
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_hunt', 'style': 'danger'}],
        ],
    },
    'help_utility_hunt_achievements': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
        🏅 <b>𝐀𝐜𝐡𝐢𝐞𝐯𝐞𝐦𝐞𝐧𝐭𝐬</b>
╰━━━━━━━━━━━━━━━━━━━━╯

Earn achievements via Hunt Wins, Streaks,
Slayer Points &amp; Badges. View them in <code>/profile</code>.

🔥 <i>Every hunt brings you closer to glory.</i>
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_hunt', 'style': 'danger'}],
        ],
    },
    'help_utility_chat': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          💬 <b>𝐀𝐈 𝐂𝐡𝐚𝐭</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• Just talk to Muichiro naturally
  <i>Includes random context-aware emoji reactions!</i>
• <code>/creset</code> — Reset your conversation history
• <code>/personality</code> — Choose Muichiro's personality
• <code>/mood</code> — Choose Muichiro's mood

✨ <i>Natural, reactive &amp; memory-aware.</i>
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility', 'style': 'danger'}],
        ],
    },
    'help_utility_translate': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
        🌐 <b>𝐓𝐫𝐚𝐧𝐬𝐥𝐚𝐭𝐨𝐫</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/tr &lt;language&gt;</code> (reply to a message)

<blockquote>
Translate text into different languages
quickly and easily.
</blockquote>

⚡ <i>Fast • Simple • Multilingual</i>
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility', 'style': 'danger'}],
        ],
    },
    'help_utility_solver': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
      🧠 <b>𝐐𝐮𝐞𝐬𝐭𝐢𝐨𝐧 𝐒𝐨𝐥𝐯𝐞𝐫</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/solve</code> — Reply to a question picture or text

✨ Supports Mathematics, Physics, Chemistry
and General Questions.

🧠 <i>Snap it • Send it • Solve it</i>
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility', 'style': 'danger'}],
        ],
    },
    'help_utility_games': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          🎮 <b>𝐆𝐚𝐦𝐞𝐬</b>
╰━━━━━━━━━━━━━━━━━━━━╯

<blockquote>
❌ <b>Tic Tac Toe</b> — 1v1 &amp; vs Bot <i>(+1 TTT Pt/win)</i>
🪨 <b>Rock Paper Scissors</b> — 1v1 &amp; vs Bot
🔴 <b>Connect 4</b> — 1v1 &amp; vs Bot <i>(+5 C4 Pts/win)</i>
🃏 <b>Uno</b> — Multiplayer card battle <i>(+10 UNO Pts/win)</i>
</blockquote>

━━━━━━━━━━━━━━━━━━━━
💰 <code>/gamepoints</code> — View all 3 game balances
<i>(Separate from Demon Hunt's Slayer Points)</i>
🎮 <i>Challenge your friends or beat Muichiro!</i>
""",
        'buttons': [
            [
                {'text': '❌ 𝐓𝐢𝐜 𝐓𝐚𝐜 𝐓𝐨𝐞', 'callback_data': 'help_utility_games_ttt', 'style': 'primary'},
                {'text': '🤖 𝐓𝐓𝐓 𝐁𝐨𝐭', 'callback_data': 'help_utility_games_tttbot', 'style': 'primary'},
            ],
            [
                {'text': '🪨 𝐑𝐏𝐒', 'callback_data': 'help_utility_games_rps', 'style': 'primary'},
                {'text': '🤖 𝐑𝐏𝐒 𝐁𝐨𝐭', 'callback_data': 'help_utility_games_rpsbot', 'style': 'primary'},
            ],
            [
                {'text': '🔴 𝐂𝐨𝐧𝐧𝐞𝐜𝐭 𝟒', 'callback_data': 'help_utility_games_connect4', 'style': 'primary'},
                {'text': '🤖 𝐂𝐨𝐧𝐧𝐞𝐜𝐭 𝟒 𝐁𝐨𝐭', 'callback_data': 'help_utility_games_connect4bot', 'style': 'primary'},
            ],
            [
                {'text': '🃏 𝐔𝐧𝐨 🃏', 'callback_data': 'help_utility_games_uno', 'style': 'success'},
            ],
            [
                {'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_games_ttt': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          ❌ <b>𝐓𝐢𝐜 𝐓𝐚𝐜 𝐓𝐨𝐞</b> ⭕
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/ttt</code> — Start a two-player game
• <code>/tttpoints</code> — Check your TTT Points
• <code>/ttttop</code> — Top 5 TTT leaderboard

Get three marks in a row horizontally,
vertically, or diagonally to win (<b>+1 TTT Point</b>).
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_games', 'style': 'danger'}],
        ],
    },
    'help_utility_games_tttbot': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
       🤖 <b>𝐓𝐢𝐜 𝐓𝐚𝐜 𝐓𝐨𝐞 𝐁𝐨𝐭</b> ⭕
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/tttbot</code> — Start a match vs Muichiro
• <code>/endtttbot</code> — End the current game
• <code>/tttpoints</code> • <code>/ttttop</code> — TTT Points &amp; Top 5

Win to earn <b>+1 TTT Point</b>!
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_games', 'style': 'danger'}],
        ],
    },
    'help_utility_games_rps': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
     🪨 <b>𝐑𝐨𝐜𝐤 𝐏𝐚𝐩𝐞𝐫 𝐒𝐜𝐢𝐬𝐬𝐨𝐫𝐬</b> 📄
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/rps</code> — Start a two-player match
• <code>/endrps</code> — End the current game
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_games', 'style': 'danger'}],
        ],
    },
    'help_utility_games_rpsbot': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
    🤖 <b>𝐑𝐨𝐜𝐤 𝐏𝐚𝐩𝐞𝐫 𝐒𝐜𝐢𝐬𝐬𝐨𝐫𝐬 𝐁𝐨𝐭</b> 📄
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/rpsbot</code> — Challenge Muichiro AI
• <code>/endrpsbot</code> — End the current game
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_games', 'style': 'danger'}],
        ],
    },
    'help_utility_games_connect4': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          🔴 <b>𝐂𝐨𝐧𝐧𝐞𝐜𝐭 𝟒</b> 🟡
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/connect4</code> — Start a two-player match
• <code>/endconnect4</code> — End the current game
• <code>/c4points</code> • <code>/c4top</code> — C4 Points &amp; Top 5

Win to earn <b>+5 C4 Points</b>!
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_games', 'style': 'danger'}],
        ],
    },
    'help_utility_games_connect4bot': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
       🤖 <b>𝐂𝐨𝐧𝐧𝐞𝐜𝐭 𝟒 𝐁𝐨𝐭</b> 🟡
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/connect4bot</code> — Challenge Muichiro AI
• <code>/endconnect4bot</code> — End the current game
• <code>/c4points</code> • <code>/c4top</code> — C4 Points &amp; Top 5

Win to earn <b>+5 C4 Points</b>!
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_games', 'style': 'danger'}],
        ],
    },
    'help_utility_games_uno': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
             🃏 <b>𝐔𝐧𝐨</b> 🃏
╰━━━━━━━━━━━━━━━━━━━━╯

<i>Inline UNO — play right inside the group! No DM needed.</i>

• <code>/uno</code> — Create a new UNO lobby
• <code>/unojoin</code> • <code>/unoleave</code> — Join or leave a match
• <code>/unostart</code> — Start the match (2+ players)
• <code>/unoopen</code> • <code>/unoclose</code> — Open or lock the lobby
• <code>/enduno</code> — End the active game
• <code>/unosettings</code> — Themes &amp; house rules (Admin)
• <code>/unostats</code> — View your wins &amp; cards played
• <code>/unopoints</code> • <code>/unotop</code> — UNO Points &amp; Top 5 (<b>+10/win</b>)
• <code>/unorules</code> — Themes &amp; game modes guide

🎨 <b>Themes:</b> Classic • Colorblind • Minimalist • No Mercy
⚙️ <b>Modes:</b> 7-0 • Bluff • Stack • Say UNO • Draw-Until-Match
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_games', 'style': 'danger'}],
        ],
    },
    'help_utility_mystery': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          🔐 <b>𝐌𝐲𝐬𝐭𝐞𝐫𝐲</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/mystery</code> — Pick today's mystery member
• <code>/guess</code> — Guess who it is
• <code>/reveal</code> — Reveal the mystery member

👀 <i>Think you can figure it out?</i>
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility', 'style': 'danger'}],
        ],
    },
    'help_utility_awards': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
         🎖️ <b>𝐀𝐰𝐚𝐫𝐝𝐬</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/awards</code> — Group daily activity leaderboard

✨ <i>Stay active. Earn your place.</i>
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility', 'style': 'danger'}],
        ],
    },
    'help_utility_weather': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          🌦️ <b>𝐖𝐞𝐚𝐭𝐡𝐞𝐫</b>
╰━━━━━━━━━━━━━━━━━━━━╯

• <code>/weather &lt;city&gt;</code> — Live city weather report
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility', 'style': 'danger'}],
        ],
    },
    'help_owner': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
      👑 <b>𝐎𝐰𝐧𝐞𝐫 𝐂𝐨𝐧𝐭𝐫𝐨𝐥 𝐑𝐨𝐨𝐦</b>
╰━━━━━━━━━━━━━━━━━━━━╯

<blockquote>
• <code>/control</code> • <code>/controlroom</code> — Interactive HQ panel
• <code>/musicconnection annie</code> — Check/confirm music API
• <code>/sendall &lt;msg&gt;</code> — Global broadcast
• <code>/users</code> • <code>/groups</code> — User &amp; group counts
• <code>/startallhunts</code> • <code>/testhunt</code> — Hunt controls
</blockquote>

━━━━━━━━━━━━━━━━━━━━
🔐 <b>Owner Only</b> • Live RAM trim, temp cleanup,
maintenance mode, reactions &amp; AutoPlay defaults.
""",
        'buttons': [
            [{'text': '⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_menu', 'style': 'danger'}],
        ],
    },
}

MAIN_MENU_BUTTONS: list[list[dict]] = [
    [
        {'text': '፠ 𝐇𝐞𝐥𝐩 & 𝐂𝐌𝐃𝐬 ፠', 'callback_data': 'help_menu', 'style': 'primary'},
    ],
    [
        {'text': '➕ 𝐀𝐝𝐝 𝐌𝐞 ➕', 'url': 'https://t.me/MuichiroX02_bot?startgroup=true', 'style': 'success'},
        {'text': '👤 𝐎𝐰𝐧𝐞𝐫 👤', 'url': 'tg://openmessage?user_id=6608396796', 'style': 'danger'},
    ],
    [
        {'text': '📢 𝐔𝐩𝐝𝐚𝐭𝐞𝐬', 'url': 'https://t.me/MuichiroUpdates', 'style': 'primary'},
        {'text': '🌐 𝐒𝐮𝐩𝐩𝐨𝐫𝐭', 'url': 'https://t.me/MuichiroSupport', 'style': 'primary'},
    ],
]

MAIN_MENU_CAPTION = """
╭━━━━━━━━━━━━━━━━━━━━╮
      👋 <b>𝐇𝐞𝐥𝐥𝐨 {mention}</b>
╰━━━━━━━━━━━━━━━━━━━━╯

I'm <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨</b> 🌫️✨

<blockquote>
🎵 <b>𝐌𝐮𝐬𝐢𝐜</b> • VC, AutoPlay, Loop &amp; Favs
🛡️ <b>𝐌𝐨𝐝𝐞𝐫𝐚𝐭𝐢𝐨𝐧</b> • Zombies, Ban, Mute &amp; Welcome
🎨 <b>𝐅𝐨𝐧𝐭 𝐒𝐭𝐮𝐝𝐢𝐨</b> • 30+ stylish Unicode fonts
💬 <b>𝐀𝐈 𝐂𝐡𝐚𝐭</b> • Smart replies + emoji reactions
🎮 <b>𝐆𝐚𝐦𝐞𝐬 &amp; 𝐇𝐮𝐧𝐭</b> • UNO, TTT, RPS, C4 &amp; Slayer Hunt
</blockquote>

━━━━━━━━━━━━━━━━━━━━
✨ <i>Tap <b>Help &amp; CMDs</b> to view every command.</i>
"""
