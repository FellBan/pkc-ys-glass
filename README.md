# PKC 音色管理后台 · Glass Edition

基于 [curtinlv/pkc-ys](https://github.com/curtinlv/pkc-ys) 改造的 PKC 音色管理后台。保留原有音色库和 `/ysList` 接口，界面重做为 Apple 毛玻璃风格，并支持 Vercel + Vercel Blob 部署。

<img width="1334" height="612" alt="image" src="https://github.com/user-attachments/assets/270eb2df-071b-4dc7-a727-c4760de93a6e" />


## 改动亮点

- Apple 风格毛玻璃 UI、统一弹窗、中文交互、右上角自动消失提示。
- 概览卡片内直接编辑、删除音色；分类和音色库实时刷新。
- 面板内修改系统名称、用户名、密码与接口密钥；修改凭据后旧会话失效。
- fish.audio 音色可按音色 ID 自动填写封面图片链接。
- CSRF 防护、安全响应头、敏感页面禁止缓存。
- Vercel Blob 持久化，写入使用 ETag 条件防止并发覆盖。

## 环境变量

复制 `.env.example` 为 `.env` 并修改。**不要提交 `.env`。**

| 变量 | 说明 |
| --- | --- |
| `PKC_TITLE` | 系统名称 |
| `PKC_USER` | 初始用户名 |
| `PKC_PASSWORD` | 初始密码 |
| `PKC_MY` | `/ysList` 接口密钥 |
| `PKC_DATA_DIR` | Docker/本地数据目录 |
| `PKC_SESSION_SECRET` | 会话签名密钥，Vercel 必填 |
| `BLOB_READ_WRITE_TOKEN` / `BLOB_STORE_ID` | Vercel Blob 存储，Vercel 必填 |

首次启动后可在「系统设置」中修改名称、账号、密码和接口密钥。面板保存的设置优先于环境变量。

## 部署

### Vercel

1. Fork 本仓库并导入 Vercel。
2. 在项目中创建并连接 Vercel Blob（私有存储）。
3. 配置 `PKC_SESSION_SECRET`、`PKC_USER`、`PKC_PASSWORD`、`PKC_MY`。
4. 部署。数据保存在 Blob 的 `pkc/ys.json` 和 `pkc/settings.json`。

Vercel 环境下如果没有 Blob，会拒绝写入，避免数据写进临时文件系统后丢失。

### Docker Compose

```bash
cp .env.example .env   # 修改账号、密码、接口密钥
docker compose up -d --build
```

音色库、系统设置和备份保存在宿主机 `./data`。

### Python

```bash
pip install -r requirements.txt
cd PKCYsManage
python main.py
```

访问 `http://127.0.0.1:39900`。未设置环境变量时，默认账号来自 `PKCYsManage/config.json`（`pkc` / `pkc`），**上线前务必修改**。

## 接口

```text
GET /ysList
```

接口密钥在「系统设置」中查看和修改。

## 测试

```bash
python -m unittest discover -s tests -v
```

## 说明

- 自带的 `PKCYsManage/ys.json` 来自上游公开音色库，存在少量历史重复项，未自动删除。
- 登录头像等界面素材随仓库公开。
- 原项目版权归原作者所有，本仓库为界面与部署改造版本。
