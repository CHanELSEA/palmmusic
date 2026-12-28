# palmmusic

每日一期音乐简报：自动生成网页 + 发邮件。

## 文件

| 文件 | 作用 |
| --- | --- |
| `music_daily.py` | 主脚本：取歌 → iTunes 元数据 → DeepSeek 写稿 → 生成 HTML → 发邮件 |
| `queue.json` | 待写的歌单（歌手 + 歌名） |
| `state.json` | 下一期编号、队列位置 |
| `site/` | 网站页面（index.html 最新一期，issue-NNN.html 往期） |
| `.github/workflows/daily.yml` | 每天 UTC 22:00（北京 06:00）自动运行 |

## 需要的 Secrets

仓库 Settings → Secrets and variables → Actions：

| Secret | 内容 |
| --- | --- |
| `DEEPSEEK_API_KEY` | DeepSeek 的 API Key |
| `MAIL_USER` | QQ 邮箱地址 |
| `MAIL_PASS` | QQ 邮箱的 16 位授权码 |
| `MAIL_TO` | 收件人邮箱，多个用英文逗号隔开 |
 
