; 最小 KRKR/KAG 样例：覆盖第 4 期契约 4.2 节的主要映射
*start | 开场
[bg storage="bg/room.png"]
【艾琳】你好，我是艾琳。[p]
[eval exp="f.hp = 10"]
[eval exp="f.hp += 2"]
[*]
[s]
[jump target=*next]

*next
「我们走吧。」
[eval exp="f.flag = true"]
[if exp="f.hp > 5"]
