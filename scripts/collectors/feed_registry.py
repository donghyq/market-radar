"""Public software sources. Each product forum is identified by its own HTTPS host."""

PUBLISHERS = {
    "量子位": ("https://www.qbitai.com/feed", r"/\d{4}/\d{2}/\d+\.html"),
    "InfoQ": ("https://www.infoq.cn/feed", r"/(?:article|video)/[\w-]+"),
    "人人都是产品经理": ("https://www.woshipm.com/feed", r"/[\w-]+/\d+\.html"),
    "少数派": ("https://sspai.com/feed", r"/post/\d+"),
    "小众软件": ("https://www.appinn.com/feed/", r"/[\w-]+/"),
    "开源中国": ("https://www.oschina.net/news/rss", r"/(?:news|doc)/\d+(?:/[\w.-]+)?"),
    "IT之家": ("https://www.ithome.com/rss/", r"/\d+/\d+/\d+\.htm"),
    "爱范儿": ("https://www.ifanr.com/feed", r"/\d+"),
}

COMMUNITIES = {
    "Obsidian 社区": ("forum.obsidian.md", "notes"),
    "Joplin 社区": ("discourse.joplinapp.org", "notes"),
    "Bitwarden 社区": ("community.bitwarden.com", "accounts"),
    "n8n 社区": ("community.n8n.io", "general_tools"),
    "Anki 社区": ("forums.ankiweb.net", "education"),
    "LibreOffice 社区": ("ask.libreoffice.org", "documents"),
    "KDE 社区": ("discuss.kde.org", "general_tools"),
    "Zorin OS 社区": ("forum.zorin.com", "general_tools"),
    "Cursor 社区": ("forum.cursor.com", "developer"),
    "Bambu Lab 社区": ("forum.bambulab.com", "robotics"),
    "Home Assistant 社区": ("community.home-assistant.io", "robotics"),
    "Godot 社区": ("forum.godotengine.org", "developer"),
    "OpenWrt 社区": ("forum.openwrt.org", "network"),
    "Fedora 社区": ("discussion.fedoraproject.org", "general_tools"),
    "Krita 社区": ("krita-artists.org", "photos"),
    "Sublime Text 社区": ("forum.sublimetext.com", "developer"),
    "Blender 社区": ("blenderartists.org", "animation"),
    "Jupyter 社区": ("discourse.jupyter.org", "developer"),
    "openHAB 社区": ("community.openhab.org", "robotics"),
    "Arduino 社区": ("forum.arduino.cc", "robotics"),
    "Audacity 社区": ("forum.audacityteam.org", "media"),
    "Elastic 社区": ("discuss.elastic.co", "developer"),
    "Rust 社区": ("users.rust-lang.org", "developer"),
    "Hugging Face 社区": ("discuss.huggingface.co", "ai"),
    "Ubuntu 社区": ("discourse.ubuntu.com", "general_tools"),
    "Manjaro 社区": ("forum.manjaro.org", "general_tools"),
    "EndeavourOS 社区": ("forum.endeavouros.com", "general_tools"),
    "openSUSE 社区": ("forums.opensuse.org", "general_tools"),
    "GNOME 社区": ("discourse.gnome.org", "general_tools"),
    "Nextcloud 社区": ("help.nextcloud.com", "general_tools"),
    "Python 社区": ("discuss.python.org", "developer"),
    "Processing 社区": ("discourse.processing.org", "developer"),
    "Swift 社区": ("forums.swift.org", "developer"),
    "Homey 社区": ("community.homey.app", "robotics"),
    "Plex 社区": ("forums.plex.tv", "media"),
    "Hugo 社区": ("discourse.gohugo.io", "developer"),
}
FEEDS = {**PUBLISHERS, **{name: (f"https://{host}/latest.rss", r"/t/(?:[^/]+/)?[0-9]+/?")
                          for name, (host, _) in COMMUNITIES.items()}}
FORUM_HOSTS = {host for host, _ in COMMUNITIES.values()}
