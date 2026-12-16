"""Check every inline JavaScript block without executing the admin page."""
import re
import subprocess
from pathlib import Path

for filename in ('web/channel_lock.html','web/safety_admin.html','web/referrals_admin.html','web/analytics_admin.html','web/card_management.html','web/learning.html','web/item_cards.html','web/custom_card_management.html','web/easy_questions.html','web/group_attacks.html','web/victory_voices.html','web/arena_management.html','web/rare_card_management.html','web/admin_coins.html','web/shop_settings.html','web/broadcasts.html','web/mode_settings.html','web/missions_admin.html','web/easter_eggs.html','web/avatar_items.html','web/playtests.html'):
    page = Path(filename).read_text(encoding="utf-8")
    scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", page, re.S | re.I)
    if not scripts:
        raise SystemExit("No admin JavaScript found: "+filename)
    for attributes, script in scripts:
        mode = ["--input-type=module"] if re.search(r'\btype\s*=\s*[\"\x27]module[\"\x27]',attributes,re.I) else []
        subprocess.run(["node", "--check", *mode, "-"], input=script.encode("utf-8"), check=True)
subprocess.run(["node", "--check", "--input-type=module", "-"],input=Path('web/arena_effect_editor.js').read_bytes(),check=True)
print("Admin JavaScript syntax OK")
