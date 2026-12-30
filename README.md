# PKC 音色管理后台 · Glass Edition

基于 [curtinlv/pkc-ys](https://github.com/curtinlv/pkc-ys) 改造的 PKC 音色管理后台。保留原有音色库和 `/ysList` 接口，界面重做为 Apple 毛玻璃风格，并支持 Vercel + Vercel Blob 部署。

[![Deploy with Vercel](https://vercel.com/button)](https://vercel.com/new/clone?repository-url=https%3A%2F%2Fgithub.com%2FFellBan%2Fpkc-ys-glass&project-name=pkc-ys-glass&repository-name=pkc-ys-glass&env=PKC_USER%2CPKC_PASSWORD%2CPKC_MY%2CPKC_SESSION_SECRET%2CBLOB_READ_WRITE_TOKEN&envDescription=Set%20login%20credentials%2C%20API%20key%2C%20random%20session%20secret%20and%20a%20private%20Vercel%20Blob%20token.%20See%20the%20README%20for%20setup.&envLink=https%3A%2F%2Fgithub.com%2FFellBan%2Fpkc-ys-glass%23vercel-%E4%B8%80%E9%94%AE%E9%83%A8%E7%BD%B2)

> 首次部署需准备私有 Vercel Blob 存储，并填写账号、密码等配置，详见下方说明。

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

### Vercel 一键部署

1. 登录 Vercel，在 Storage 中创建一个 **Private（私有）Blob**，为新实例单独创建存储，获取它的 `BLOB_READ_WRITE_TOKEN`。不要使用生产实例的令牌部署演示项目。
2. 点击 README 顶部的 **Deploy with Vercel** 按钮，选择 Git 账号并创建项目。
3. 按部署页提示填写以下必填项，然后点击 Deploy：

| 配置 | 填写内容 |
| --- | --- |
| `PKC_USER` | 自己设置的登录用户名 |
| `PKC_PASSWORD` | 自己设置的强密码 |
| `PKC_MY` | 自己设置的音色接口访问密钥 |
| `PKC_SESSION_SECRET` | 独立生成的长随机字符串，重部署时保持一致 |
| `BLOB_READ_WRITE_TOKEN` | 第一步私有 Blob 的读写令牌 |

可在本机生成会话密钥，生成结果只填入 Vercel，不要提交到 Git：

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

4. 部署完成后打开域名，用填写的账号密码登录。新建 Blob 的音色库初始为空，可在面板中添加音色或导入仓库自带的公开 `PKCYsManage/ys.json`。

数据保存在私有 Blob 的 `pkc/ys.json` 和 `pkc/settings.json`。标准 Blob 读写令牌可解析出存储 ID；只有无法解析时才需要补填 `BLOB_STORE_ID`。环境变量调整后需要重新部署才能生效。

部署按钮使用 [Vercel 官方 Deploy Button](https://vercel.com/docs/deploy-button) 流程，会在你的 Git 账号下复制仓库并提示填写必填环境变量。按钮不会替你创建 Blob；Vercel 环境下没有 Blob 会拒绝读取和写入，避免把临时文件当作持久化存储。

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
