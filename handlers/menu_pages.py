"""Static inline-menu page definitions extracted from the legacy button_callback."""

MENU_PAGES: dict[str, dict] = {
    'help_menu': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
       📚 <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨 𝐇𝐞𝐥𝐩</b>
╰━━━━━━━━━━━━━━━━━━━━╯

✨ <i>Explore my commands & features</i>

🔵 <b>𝐆𝐂 𝐌𝐚𝐧𝐚𝐠𝐞𝐦𝐞𝐧𝐭</b>
<i>Moderation • Admin • Welcome</i>

🟢 <b>𝐔𝐭𝐢𝐥𝐢𝐭𝐲 𝐂𝐨𝐦𝐦𝐚𝐧𝐝𝐬</b>
<i>Chat • Tools • Games • More</i>

🎵 <b>𝐌𝐮𝐬𝐢𝐜</b>
<i>Play • Queue • Player • Voice Chat</i>

━━━━━━━━━━━━━━━━━━━━

💫 <b>Select a category below.</b>
""",
        'buttons': [
            [
                {'text': ' 🛡️ 𝐆𝐂 𝐌𝐚𝐧𝐚𝐠𝐞𝐦𝐞𝐧𝐭', 'callback_data': 'help_gc', 'style': 'primary'},
            ],
            [
                {'text': ' 🛠️ 𝐔𝐭𝐢𝐥𝐢𝐭𝐲 𝐂𝐨𝐦𝐦𝐚𝐧𝐝𝐬', 'callback_data': 'help_utility', 'style': 'primary'},
                {'text': ' 🎵 𝐌𝐮𝐬𝐢𝐜', 'callback_data': 'help_music', 'style': 'success'},
            ],
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'main_menu', 'style': 'danger'},
            ],
        ],
    },
    'help_music': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          🎵 <b>𝐌𝐮𝐬𝐢𝐜</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🎧 <b>Muichiro Music</b>

<code>/play &lt;song&gt;</code> — Play or queue a track
<code>/audio &lt;song&gt;</code> — Send the audio file
<code>/video &lt;query&gt;</code> — Download a video through Annie
<code>/vplay &lt;query&gt;</code> — Play a video in the group voice chat
<code>/pause</code> — Pause playback
<code>/resume</code> — Resume playback
<code>/skip</code> — Skip the current track
<code>/stop</code> — Stop &amp; clear the queue
<code>/queue</code> — View the queue
<code>/fav</code> — Show your favourite songs
<code>/playfav all</code> — Queue all your favourites
<code>/playfav &lt;number&gt;</code> — Play a numbered favourite

━━━━━━━━━━━━━━━━━━━━

🎛️ <i>Live tracker • Queue • Voice Chat</i>

✨ <b>Choose a section below.</b>
""",
        'buttons': [
            [
                {'text': ' ▶️ 𝐏𝐥𝐚𝐲', 'callback_data': 'help_music_play', 'style': 'success'},
                {'text': ' 🎛️ 𝐏𝐥𝐚𝐲𝐞𝐫', 'callback_data': 'help_music_player', 'style': 'primary'},
            ],
            [
                {'text': ' 📋 𝐐𝐮𝐞𝐮𝐞', 'callback_data': 'help_music_queue', 'style': 'primary'},
                {'text': ' ⏯️ 𝐂𝐨𝐧𝐭𝐫𝐨𝐥𝐬', 'callback_data': 'help_music_controls', 'style': 'primary'},
            ],
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_menu', 'style': 'danger'},
            ],
        ],
    },
    'help_music_play': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
         ▶️ <b>𝐏𝐥𝐚𝐲</b>
╰━━━━━━━━━━━━━━━━━━━━╯

<code>/play &lt;song name&gt;</code>

🎵 Searches for the requested track and starts playback in the voice chat.

💡 You can add another song while one is playing to build the queue.
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_music', 'style': 'danger'},
            ],
        ],
    },
    'help_music_player': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
        🎛️ <b>𝐏𝐥𝐚𝐲𝐞𝐫</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🎧 Interactive Now Playing panel

⏹️ Stop   ⏪ 10s   ⏸️ Pause   10s ⏩   📋 Queue
📈 Live button tracker

✨ Each new track gets its own fresh player card and artwork.
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_music', 'style': 'danger'},
            ],
        ],
    },
    'help_music_queue': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          📋 <b>𝐐𝐮𝐞𝐮𝐞</b>
╰━━━━━━━━━━━━━━━━━━━━╯

<code>/queue</code> — View queued tracks

🎶 Add songs with <code>/play</code> while music is already playing.

⚡ The queue continues automatically when the current track ends.
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_music', 'style': 'danger'},
            ],
        ],
    },
    'help_music_controls': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
        ⏯️ <b>𝐂𝐨𝐧𝐭𝐫𝐨𝐥𝐬</b>
╰━━━━━━━━━━━━━━━━━━━━╯

⏹️ Stop / ⏪ 10s / ⏸️ Pause / 10s ⏩
📋 Queue / ⏭️ Next
📈 Live tracker updates on the player buttons

🎵 <i>Fast, clean and built for voice chat.</i>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_music', 'style': 'danger'},
            ],
        ],
    },
    'help_gc': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
      🛡️ <b>𝐆𝐂 𝐌𝐚𝐧𝐚𝐠𝐞𝐦𝐞𝐧𝐭</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🔨 <b>𝐌𝐨𝐝𝐞𝐫𝐚𝐭𝐢𝐨𝐧</b>

👮 <b>𝐀𝐝𝐦𝐢𝐧 𝐓𝐨𝐨𝐥𝐬</b>

👋 <b>𝐖𝐞𝐥𝐜𝐨𝐦𝐞</b>

━━━━━━━━━━━━━━━━━━━━

✨ <i>Select a section below.</i>
""",
        'buttons': [
            [
                {'text': ' 🔨 𝐌𝐨𝐝𝐞𝐫𝐚𝐭𝐢𝐨𝐧', 'callback_data': 'help_gc_moderation', 'style': 'primary'},
            ],
            [
                {'text': ' 👮 𝐀𝐝𝐦𝐢𝐧 𝐓𝐨𝐨𝐥𝐬', 'callback_data': 'help_gc_admin', 'style': 'primary'},
            ],
            [
                {'text': ' 👋 𝐖𝐞𝐥𝐜𝐨𝐦𝐞', 'callback_data': 'help_gc_welcome', 'style': 'primary'},
            ],
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_menu', 'style': 'danger'},
            ],
        ],
    },
    'help_gc_moderation': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
        🔨 <b>𝐌𝐨𝐝𝐞𝐫𝐚𝐭𝐢𝐨𝐧</b>
╰━━━━━━━━━━━━━━━━━━━━╯

👤 <b>Member Management</b>

🔨 /ban
<i>Ban a member.</i>

🔓 /unban
<i>Remove a member's ban.</i>

🔇 /mute
<i>Mute a member.</i>

🔊 /unmute
<i>Unmute a member.</i>

━━━━━━━━━━━━━━━━━━━━

🔐 <b>Admins Only</b>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_gc', 'style': 'danger'},
            ],
        ],
    },
    'help_gc_admin': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
        👮 <b>𝐀𝐝𝐦𝐢𝐧 𝐓𝐨𝐨𝐥𝐬</b>
╰━━━━━━━━━━━━━━━━━━━━╯

⭐ <b>Admin Management</b>

• /promote — Promote a member
• /demote — Remove admin privileges
• /admins — View group admins

📢 <b>Mass Mention</b>

• /tagall — Mention group members
• /stoptag — Stop an active tagall

━━━━━━━━━━━━━━━━━━━━

🔐 <b>Admins Only</b>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_gc', 'style': 'danger'},
            ],
        ],
    },
    'help_gc_welcome': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
       👋 <b>𝐖𝐞𝐥𝐜𝐨𝐦𝐞 𝐒𝐲𝐬𝐭𝐞𝐦</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🌸 <b>Welcome Commands</b>

• /setwelcome
  <i>Set a custom welcome message.</i>

• /welcome [on/off]
  <i>Enable or disable welcome messages.</i>

━━━━━━━━━━━━━━━━━━━━

✨ <i>Make your group feel more welcoming.</i>

🔐 <b>Admins Only</b>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_gc', 'style': 'danger'},
            ],
        ],
    },
    'help_utility': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
      🛠️ <b>𝐔𝐭𝐢𝐥𝐢𝐭𝐲 𝐂𝐨𝐦𝐦𝐚𝐧𝐝𝐬</b>
╰━━━━━━━━━━━━━━━━━━━━╯

💬 <b>AI Chat</b>
🌐 <b>Translation</b>
🧠 <b>Question Solver</b>
🎮 <b>Games</b>
🔐 <b>Mystery</b>
🎖️ <b>Awards</b>
⚔️ <b>Demon Slayer Hunt</b>
🌦️ <b>Weather</b>

━━━━━━━━━━━━━━━━━━━━

✨ <i>Select a section below.</i>
""",
        'buttons': [
            [
                {'text': ' 💬 𝐀𝐈 𝐂𝐡𝐚𝐭', 'callback_data': 'help_utility_chat', 'style': 'primary'},
                {'text': ' 🌐 𝐓𝐫𝐚𝐧𝐬𝐥𝐚𝐭𝐞', 'callback_data': 'help_utility_translate', 'style': 'primary'},
            ],
            [
                {'text': ' 🧠 𝐒𝐨𝐥𝐯𝐞𝐫', 'callback_data': 'help_utility_solver', 'style': 'primary'},
                {'text': ' 🎮 𝐆𝐚𝐦𝐞𝐬', 'callback_data': 'help_utility_games', 'style': 'primary'},
            ],
            [
                {'text': ' 🔐 𝐌𝐲𝐬𝐭𝐞𝐫𝐲', 'callback_data': 'help_utility_mystery', 'style': 'primary'},
                {'text': ' 🎖️ 𝐀𝐰𝐚𝐫𝐝𝐬', 'callback_data': 'help_utility_awards', 'style': 'primary'},
            ],
            [
                {'text': ' ⚔️ 𝐃𝐞𝐦𝐨𝐧 𝐒𝐥𝐚𝐲𝐞𝐫 𝐇𝐮𝐧𝐭', 'callback_data': 'help_utility_hunt', 'style': 'primary'},
            ],
            [
                {'text': ' 🌦️ 𝐖𝐞𝐚𝐭𝐡𝐞𝐫', 'callback_data': 'help_utility_weather', 'style': 'primary'},
            ],
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_menu', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_hunt': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
   ⚔️ <b>𝐃𝐞𝐦𝐨𝐧 𝐒𝐥𝐚𝐲𝐞𝐫 𝐌𝐲𝐬𝐭𝐞𝐫𝐲 𝐇𝐮𝐧𝐭</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🌙 <b>Hunt • Guess • Earn • Collect</b>

⚔️ <b>Mystery Hunts</b>
🎯 Guess hidden Demon Slayers
💎 Earn Slayer Points
🔥 Build winning streaks

👤 <b>Slayer Profile</b>
🏆 <b>Global Rankings</b>
🏪 <b>Slayer Store</b>
🎒 <b>Inventory & Collection</b>
🏅 <b>Achievements & Badges</b>

━━━━━━━━━━━━━━━━━━━━

✨ <i>Select a section below.</i>
""",
        'buttons': [
            [
                {'text': ' ⚔️ 𝐇𝐮𝐧𝐭', 'callback_data': 'help_utility_hunt_commands', 'style': 'primary'},
                {'text': ' 🏪 𝐒𝐭𝐨𝐫𝐞', 'callback_data': 'help_utility_hunt_store', 'style': 'primary'},
            ],
            [
                {'text': ' 👤 𝐏𝐫𝐨𝐟𝐢𝐥𝐞', 'callback_data': 'help_utility_hunt_profile', 'style': 'primary'},
                {'text': ' 🎒 𝐈𝐧𝐯𝐞𝐧𝐭𝐨𝐫𝐲', 'callback_data': 'help_utility_hunt_inventory', 'style': 'primary'},
            ],
            [
                {'text': ' 🏆 𝐑𝐚𝐧𝐤𝐢𝐧𝐠', 'callback_data': 'help_utility_hunt_ranking', 'style': 'primary'},
                {'text': ' 🏅 𝐀𝐜𝐡𝐢𝐞𝐯𝐞𝐦𝐞𝐧𝐭𝐬', 'callback_data': 'help_utility_hunt_achievements', 'style': 'primary'},
            ],
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_hunt_commands': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
       ⚔️ <b>𝐇𝐮𝐧𝐭 𝐂𝐨𝐦𝐦𝐚𝐧𝐝𝐬</b>
╰━━━━━━━━━━━━━━━━━━━━╯

⚔️ <code>/g &lt;name&gt;</code>
<i>Guess the hidden Demon Slayer.</i>

💎 <code>/balance</code>
<i>Check Slayer Points & hunting progress.</i>

👤 <code>/profile</code>
<i>View your Slayer Profile, rank & badge.</i>

🏆 <code>/top5</code>
<i>View the Global Top 5 Slayers.</i>

📊 <code>/huntstats</code>
<i>View your group's hunt statistics.</i>

━━━━━━━━━━━━━━━━━━━━

🔥 <i>Hunt faster. Guess smarter. Rise higher.</i>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_hunt', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_hunt_store': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          🏪 <b>𝐒𝐥𝐚𝐲𝐞𝐫 𝐒𝐭𝐨𝐫𝐞</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🏪 <code>/store</code>
<i>Browse available Slayer Store items.</i>

🛒 <code>/buy &lt;item id&gt;</code>
<i>Purchase an item using Slayer Points.</i>

🎒 <code>/inventory</code>
<i>View your collected items.</i>

🎖️ <code>/equipbadge &lt;item id&gt;</code>
<i>Equip a badge from your collection.</i>

━━━━━━━━━━━━━━━━━━━━

💎 <i>Earn points. Build your collection.</i>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_hunt', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_hunt_profile': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          👤 <b>𝐒𝐥𝐚𝐲𝐞𝐫 𝐏𝐫𝐨𝐟𝐢𝐥𝐞</b>
╰━━━━━━━━━━━━━━━━━━━━╯

👤 <code>/profile</code>

View your complete Slayer Profile.

💎 Slayer Points
🏆 Rank
⚔️ Hunts Won
🎯 Total Guesses
🔥 Win Streak
🏅 Best Streak
🎖️ Equipped Badge
🎒 Collection
🏪 Store Statistics

━━━━━━━━━━━━━━━━━━━━

✨ <i>Build your Slayer legacy.</i>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_hunt', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_hunt_inventory': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          🎒 <b>𝐈𝐧𝐯𝐞𝐧𝐭𝐨𝐫𝐲</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🎒 <code>/inventory</code>

View your Slayer Store collection.

🏪 Purchased Items
🎖️ Collected Badges
💎 Purchase Statistics
🏅 Equipped Badge

🎖️ <code>/equipbadge &lt;item id&gt;</code>
<i>Equip a badge from your collection.</i>

━━━━━━━━━━━━━━━━━━━━

✨ <i>Collect them all.</i>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_hunt', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_hunt_ranking': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          🏆 <b>𝐒𝐥𝐚𝐲𝐞𝐫 𝐑𝐚𝐧𝐤𝐢𝐧𝐠</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🏆 <code>/top5</code>

View the Global Top 5 Slayers.

🌍 Rankings are shared across
all groups.

💎 Earn more Slayer Points
⚔️ Win more hunts
🔥 Build your streak
🏆 Climb the leaderboard

━━━━━━━━━━━━━━━━━━━━

👑 <i>Only the strongest reach the top.</i>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_hunt', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_hunt_achievements': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
        🏅 <b>𝐀𝐜𝐡𝐢𝐞𝐯𝐞𝐦𝐞𝐧𝐭𝐬</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🏅 Earn achievements by winning
hunts and building your Slayer record.

⚔️ Hunt Wins
🔥 Win Streaks
🏆 Best Streak
💎 Slayer Progress
🎖️ Badges & Collection

👤 Your achievements can be viewed
through <code>/profile</code>.

━━━━━━━━━━━━━━━━━━━━

🔥 <i>Every hunt brings you closer to glory.</i>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_hunt', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_chat': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          💬 <b>𝐀𝐈 𝐂𝐡𝐚𝐭</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🤖 <b>Muichiro AI</b>

💬 Just talk to Muichiro
<i>Chat naturally with the bot.</i>

🧹 /creset
<i>Reset your conversation.</i>

🎭 /personality
<i>Choose Muichiro's personality.</i>

🌤️ /mood
<i>Choose Muichiro's mood.</i>

━━━━━━━━━━━━━━━━━━━━

✨ <i>Chat naturally with Muichiro.</i>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_translate': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
        🌐 <b>𝐓𝐫𝐚𝐧𝐬𝐥𝐚𝐭𝐨𝐫</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🌍 <b>/tr</b>

<blockquote>
Translate text into different
languages quickly and easily.
</blockquote>

💡 <b>Usage</b>

<code>/tr [reply] [language]</code>

━━━━━━━━━━━━━━━━━━━━

⚡ <i>Fast • Simple • Multilingual</i>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_solver': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
      🧠 <b>𝐐𝐮𝐞𝐬𝐭𝐢𝐨𝐧 𝐒𝐨𝐥𝐯𝐞𝐫</b>
╰━━━━━━━━━━━━━━━━━━━━╯

📸 <b>/solve</b>

Send a question picture and
Muichiro will analyze it and
provide a solution.

✨ Supports:

• Mathematics
• Physics
• Chemistry
• General questions

━━━━━━━━━━━━━━━━━━━━

🧠 <i>Snap it • Send it • Solve it</i>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_games': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          🎮 <b>𝐆𝐚𝐦𝐞𝐬</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🎮 <b>Muichiro Games</b>

❌ Tic Tac Toe ⭕
🃏 Uno 🃏
🪨 Rock Paper Scissors 📄
🔴 Connect 4 🟡
♟️ Chess ♟️

━━━━━━━━━━━━━━━━━━━━

🎮 <i>Challenge your friends, or try to beat Me!</i>
""",
        'buttons': [
            [
                {'text': '❌Tic Tac Toe⭕', 'callback_data': 'help_utility_games_ttt', 'style': 'primary'},
                {'text': '🤖Tic Tac Toe Bot', 'callback_data': 'help_utility_games_tttbot', 'style': 'primary'},
            ],
            [
                {'text': '🪨Rock Paper Scissors📄', 'callback_data': 'help_utility_games_rps', 'style': 'primary'},
                {'text': '🤖RPS Bot', 'callback_data': 'help_utility_games_rpsbot', 'style': 'primary'},
            ],
            [
                {'text': '🔴Connect 4', 'callback_data': 'help_utility_games_connect4', 'style': 'primary'},
                {'text': '🤖Connect 4 Bot', 'callback_data': 'help_utility_games_connect4bot', 'style': 'primary'},
            ],
            [
                {'text': '♟️Chess', 'callback_data': 'help_utility_games_chess', 'style': 'primary'},
                {'text': '🤖Chess Bot', 'callback_data': 'help_utility_games_chessbot', 'style': 'primary'},
            ],
            [
                {'text': '🃏Uno🃏', 'callback_data': 'help_utility_games_uno', 'style': 'primary'},
            ],
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_games_ttt': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          ❌ <b>𝐓𝐢𝐜 𝐓𝐚𝐜 𝐓𝐨𝐞</b> ⭕
╰━━━━━━━━━━━━━━━━━━━━╯

🧾 <b>Commands</b>

<code>/ttt</code> — Start a new game
<code>/endttt</code> — End the current game

<blockquote>
❌⭕ <b>Tic Tac Toe</b> is a classic
two-player game played on a 3×3 grid.

Get three of your marks in a
horizontal, vertical, or diagonal
row to win.
</blockquote>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_games', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_games_tttbot': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
       🤖 <b>𝐓𝐢𝐜 𝐓𝐚𝐜 𝐓𝐨𝐞 𝐁𝐨𝐭</b> ⭕
╰━━━━━━━━━━━━━━━━━━━━╯

🧾 <b>Commands</b>

<code>/tttbot</code> — Start a new game
<code>/endtttbot</code> — End the current game

<blockquote>
🤖 Play Tic Tac Toe against
Muichiro's AI and try to defeat it!
</blockquote>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_games', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_games_rps': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
     🪨 <b>𝐑𝐨𝐜𝐤 𝐏𝐚𝐩𝐞𝐫 𝐒𝐜𝐢𝐬𝐬𝐨𝐫𝐬</b> 📄
╰━━━━━━━━━━━━━━━━━━━━╯

🧾 <b>Commands</b>

<code>/rps</code> — Start a new game
<code>/endrps</code> — End the current game

<blockquote>
🪨 Rock beats scissors.
📄 Paper beats rock.
✂️ Scissors beats paper.
</blockquote>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_games', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_games_rpsbot': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
    🤖 <b>𝐑𝐨𝐜𝐤 𝐏𝐚𝐩𝐞𝐫 𝐒𝐜𝐢𝐬𝐬𝐨𝐫𝐬 𝐁𝐨𝐭</b> 📄
╰━━━━━━━━━━━━━━━━━━━━╯

🧾 <b>Commands</b>

<code>/rpsbot</code> — Start a new game
<code>/endrpsbot</code> — End the current game

<blockquote>
🤖 Challenge Muichiro's AI in
a game of Rock Paper Scissors!
</blockquote>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_games', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_games_connect4': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          🔴 <b>𝐂𝐨𝐧𝐧𝐞𝐜𝐭 𝟒</b> 🟡
╰━━━━━━━━━━━━━━━━━━━━╯

🧾 <b>Commands</b>

<code>/connect4</code> — Start a new game
<code>/endconnect4</code> — End the current game

<blockquote>
🔴🟡 Connect four discs in a
horizontal, vertical, or diagonal
line before your opponent.
</blockquote>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_games', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_games_connect4bot': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
       🤖 <b>𝐂𝐨𝐧𝐧𝐞𝐜𝐭 𝟒 𝐁𝐨𝐭</b> 🟡
╰━━━━━━━━━━━━━━━━━━━━╯

🧾 <b>Commands</b>

<code>/connect4bot</code> — Start a new game
<code>/endconnect4bot</code> — End the current game

<blockquote>
🤖 Challenge Muichiro's AI in
Connect 4 and try to outsmart it!
</blockquote>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_games', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_games_chess': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
            🎯 <b>𝐂𝐡𝐞𝐬𝐬</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🧾 <b>Commands</b>

<code>/chess</code> — Start a new game
<code>/endchess</code> — End the current game

<blockquote>
♟️ <b>Chess</b> is a two-player
strategy game. Checkmate the
opponent's king to win.
</blockquote>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_games', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_games_chessbot': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          🤖 <b>𝐂𝐡𝐞𝐬𝐬 𝐁𝐨𝐭</b> 🏁
╰━━━━━━━━━━━━━━━━━━━━╯

🧾 <b>Commands</b>

<code>/chessbot</code> — Start a new game
<code>/endchessbot</code> — End the current game

<blockquote>
🤖 Challenge Muichiro's Chess AI
and try to checkmate it!
</blockquote>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_games', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_games_uno': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
             🃏 <b>𝐔𝐧𝐨</b> 🃏
╰━━━━━━━━━━━━━━━━━━━━╯

🧾 <b>Commands</b>

<code>/uno</code> — Start a new game
<code>/enduno</code> — End the current game

<blockquote>
🃏 Match cards by color or number
and be the first player to empty
your hand.
</blockquote>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility_games', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_mystery': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          🔐 <b>𝐌𝐲𝐬𝐭𝐞𝐫𝐲</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🎭 <b>Mystery Member</b>

🔐 /mystery
<i>Choose a mystery member.</i>

❓ /guess
<i>Guess who the mystery member is.</i>

━━━━━━━━━━━━━━━━━━━━

👀 <i>Think you can figure it out?</i>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_awards': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
         🎖️ <b>𝐀𝐰𝐚𝐫𝐝𝐬</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🏆 <b>/awards</b>

See your group's daily activity
awards and discover its most
active members.

━━━━━━━━━━━━━━━━━━━━

✨ <i>Stay active. Earn your place.</i>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility', 'style': 'danger'},
            ],
        ],
    },
    'help_utility_weather': {
        'caption': """
╭━━━━━━━━━━━━━━━━━━━━╮
          🌦️ <b>𝐖𝐞𝐚𝐭𝐡𝐞𝐫</b>
╰━━━━━━━━━━━━━━━━━━━━╯

🌦️ <b>/weather</b>

Check the weather of a city.

━━━━━━━━━━━━━━━━━━━━

🌍 <i>Useful information,
right at your fingertips.</i>
""",
        'buttons': [
            [
                {'text': ' ⬅️ 𝐁𝐚𝐜𝐤', 'callback_data': 'help_utility', 'style': 'danger'},
            ],
        ],
    },
}

MAIN_MENU_BUTTONS: list[list[dict]] = [
    [
        {'text': '፠ 𝐇𝐞𝐥𝐩 & 𝘾𝙈𝘿𝙨 ፠', 'callback_data': 'help_menu', 'style': 'primary'},
    ],
    [
        {'text': ' ➕𝐀𝐝𝐝 𝐌𝐞➕', 'url': 'https://t.me/MuichiroX02_bot?startgroup=true', 'style': 'success'},
        {'text': ' 👤𝐎𝐰𝐧𝐞𝐫👤', 'url': 'https://t.me/NyxLuciferX02', 'style': 'danger'},
    ],
    [
        {'text': ' 📢𝐔𝐩𝐝𝐚𝐭𝐞𝐬📢', 'url': 'https://t.me/MuichiroUpdates', 'style': 'primary'},
        {'text': ' 🌐𝐒𝐮𝐩𝐩𝐨𝐫𝐭🌐', 'url': 'https://t.me/MuichiroSupport', 'style': 'primary'},
    ],
]

MAIN_MENU_CAPTION = """
╭━━━━━━━━━━━━━━━━━━━━╮
      👋 <b>𝐇𝐞𝐥𝐥𝐨 {mention}</b>
╰━━━━━━━━━━━━━━━━━━━━╯

I'm <b>𝐌𝐮𝐢𝐜𝐡𝐢𝐫𝐨</b> 😎

<blockquote>
🍭 You can add me to your group and
use my commands to manage your
group, play games, chat with me,
and more....!
</blockquote>

━━━━━━━━━━━━━━━━━━━━

✨ <i>Click on Help & Commands to
get my full list of features.</i>
"""
