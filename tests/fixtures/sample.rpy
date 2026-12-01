# 最小 Ren'Py 样例：覆盖第 4 期契约 4.2 节的主要映射
define e = Character("艾琳")
define config.name = _("导入测试")

label start:
    scene bg room
    show eileen happy at left
    with dissolve
    e "你好，我是艾琳。"
    "这是一句旁白。"
    $ hp = 10
    menu:
        "继续":
            jump next
        "离开":
            jump ending

label next:
    e "下一句台词。"
    with fade
    jump ending

label ending:
    "剧本结束。"
    return
