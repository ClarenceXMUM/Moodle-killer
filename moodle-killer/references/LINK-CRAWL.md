# 云盘链接抓取（`mod/url` → SharePoint / OneDrive 共享）

> 用户 2026-10-06 的原话：「他把文件藏在 OneDrive 云盘里面，也就是要在这个链接里面再点开
> Lecture Notes 才能进得去，不知道这么深的入口你能不能下载得到。」—— 能，这份写清怎么做到的、边界在哪。

## 一、实测链路（2026-10-06 真机取证，全部非推测）

老师给的链接形如：

```
https://<租户>-my.sharepoint.com/:f:/g/personal/<用户>/<token>?e=xxxx
```

`:f:` = 文件夹共享（`:w:`/`:b:` 等是别的形态）。抓取三步：

| # | 做什么 | 实测结果 |
|---|---|---|
| 1 | **先 GET 这个共享链接** | 匿名可读时返回 200 的网页（**不是**登录页），并顺手拿到 `FedAuth` cookie —— 后面调站内接口的钥匙 |
| 2 | `GET <站点>/_api/v2.0/shares/u!<base64url>/root` | 拿到目录自己的 `id` 与 `parentReference.driveId` |
| 3 | `GET <站点>/_api/v2.0/drives/<driveId>/items/<itemId>/children` | 子项列表；是文件夹就递归，是文件就记下 `@content.downloadUrl` |
| 4 | `GET @content.downloadUrl` | **自带 tempauth，全新会话、不带 cookie 也能下**（实测 8,893,096 bytes 真 PDF） |

⚠️ **别用这两条废掉的通道**：`api.onedrive.com/v1.0/shares/…` 返回 `User migrated`；
`graph.microsoft.com` 无 token 一律 401。

## 二、落点与编排

抓到的文件进**类别桶**（见 SKILL.md 规则 13）：

```
<课程>/<桶>/<活动名>/<云盘内相对路径>/<文件>
```

- 活动名与桶名重复时不套那一层（活动就叫 `Lecture Notes` → `<课程>/Lecture Notes/<文件>`）
- 云盘里老师分的子目录**原样保留**（`桶/活动名/Week 1/xxx.pdf`）

## 三、预算与缓存（不对每日扫描造成负担）

| 闸门 | 默认 | 为什么 |
|---|---|---|
| `download.link_max_depth` | 4 层 | 防病态深目录把整轮拖死 |
| `download.link_max_files` | 200 个 | 同上 |
| `download.link_max_seconds` | 60 秒 | 单链接墙钟上限，超了本轮先停、下一轮续抓 |
| `download.link_crawl_interval_hours` | 20 小时 | 同一链接一天最多列一次目录（`mk test` + `mk fresh` 连跑不会翻倍消耗） |

- **超预算不报错**：已抓到的照下，没抓完的下一轮继续（`truncated` 时**免除**每日缓存限制，立刻续抓）。
- **缓存里绝不存下载地址**：`downloadUrl` 里的 tempauth 会过期，拿过期地址续抓＝承诺做不到。
  缓存只存「目录清单元数据 + 谁已下过」，续抓＝**重新列目录 + 按 `id`/`eTag` 跳过已下好的**。
- 缓存文件：`~/.moodle-killer/state/linkcache_<摘要>.json`（摘要取自链接去掉 `e=` 参数后的身份，
  免得每次点击都算成新链接）。
- 「已报过抓不到」的名单：`~/.moodle-killer/state/links_course_<课程id>.json`。

## 四、失败怎么分档（决定「只报一次」还是「每轮重试」）

| 情况 | 判定 | 报法 |
|---|---|---|
| 要登录才能看（不是匿名共享） | `needs_login` | **只报一次**（永远好不了，天天报就是噪音） |
| 链接指向的不是云盘（Google Drive / 网盘网页…） | 识别出来 | **只报一次**：「指向 xxx，抓不了 —— 需要时自己点开」 |
| 共享目录被删 / 权限失效（404/403） | `needs_login` | 只报一次 |
| 网络抽风 / 超时 / 单文件下载失败 | 会自愈 | **每轮自动重试**，并让该链接的缓存立刻失效（不等 20 小时） |

**任何一种都不会把整轮扫描判成失败**：它们是逐文件级 ⚠ 警告，报告照发（沿用 2026-10-02 立的分层规矩）。

## 五、关掉它

```bash
mk set 云盘抓取 false        # 或者 mk set download.link_crawl false
```

关掉后：不再抓云盘、不再产生相关提示；**已下载的文件原样留着**，不会自动删。
