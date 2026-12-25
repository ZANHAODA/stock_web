# 用 .cn 域名 + Cloudflare Tunnel 对外提供服务

适用于：云服务器**没有公网 IP**（或组织政策禁止绑定外部 IP）的项目，例如 Google Cloud 被
`compute.vmExternalIpAccess` 限制实例、只能出站不能入站的情况。

流量路径：

```
用户浏览器 --HTTPS--> Cloudflare 边缘 --隧道--> 服务器 cloudflared --> web:8000（FastAPI）
```

特点：不需要公网 IP、不需要开放 80/443、HTTPS 由 Cloudflare 提供、免费。

---

## 一、买域名（.cn）

1. 在阿里云（万网）、腾讯云、华为云任一平台购买 `.cn` 域名，首年约 ¥20~40，续费 ¥35~45/年。
2. `.cn` 必须做**实名认证**（上传身份证，1~2 个工作日审核），未实名会暂停解析。
3. 实名通过后，域名即可正常解析。

> 备案说明：ICP 备案针对「中国大陆境内接入的服务器」。本项目的服务器在香港/境外，
> 通过 Cloudflare 隧道对外，**不需要备案**。若以后换成国内机房或国内 CDN，则必须先备案。

## 二、把域名接入 Cloudflare（免费套餐）

1. 注册 https://dash.cloudflare.com → Add a site → 输入你的 `.cn` 域名 → 选 **Free**。
2. Cloudflare 会给两个 NS，例如 `xxx.ns.cloudflare.com`、`yyy.ns.cloudflare.com`。
3. 回到域名注册商控制台 → 域名 → DNS 修改 / 修改 DNS 服务器 → 填入这两个 NS。
4. 等待生效（几分钟到 24 小时），Cloudflare 后台状态变为 **Active**。

> 必须把 NS 交给 Cloudflare，隧道绑定自定义域名（Public Hostname）才能自动生成 DNS 记录。

## 三、创建隧道并拿到 token

1. Cloudflare 后台 → **Zero Trust** → Networks → **Tunnels** → Create a tunnel。
2. 连接器选 **Cloudflared**，命名如 `stock-web`，保存。
3. 页面会给出安装命令，其中 `--token` 后面那一长串就是 `TUNNEL_TOKEN`（复制备用）。
4. 同一页面进入 **Public Hostname** 标签 → Add a public hostname：
   - Subdomain：`stock`（或 `www`，也可留空用根域名）
   - Domain：你的 `.cn` 域名
   - Path：留空
   - Service → Type：`HTTP`，URL：**`web:8000`**
     （隧道容器与 web 在同一 docker 网络，可直接用服务名；不用写 localhost）
5. 保存后 DNS 记录会自动生成，形如 `stock.example.cn  CNAME  <tunnel-id>.cfargotunnel.com`。

## 四、服务器上启用隧道

```bash
cd /opt/stock_web/deploy

# 写入 token 与访问域名（域名只用于部署脚本打印地址）
cat >> .env <<'EOF'
TUNNEL_TOKEN=粘贴你的token
TUNNEL_HOST=stock.example.cn
EOF

# 一条命令重部署：脚本会自动停用 Caddy，并带上 tunnel 服务启动
cd /opt/stock_web && sudo bash deploy/deploy.sh
```

脚本检测到 `TUNNEL_TOKEN` 后的行为：

- `docker compose stop caddy`（HTTPS 已由 Cloudflare 提供，Caddy 不再需要）
- `docker compose --profile tunnel up -d --build`
- 打印 `https://TUNNEL_HOST`

验证：

```bash
docker compose -f /opt/stock_web/deploy/docker-compose.yml ps      # tunnel 应为 Up
curl -s https://stock.example.cn/api/health
```

## 五、日常维护

```bash
cd /opt/stock_web/deploy
docker compose logs -f tunnel          # 隧道日志（连接状态、重启原因）
docker compose restart tunnel          # 重启隧道
docker compose ps                      # 查看全部容器
```

更新代码后仍然只需 `sudo bash deploy/deploy.sh`，隧道不会重复创建（token 复用）。

## 六、常见问题

**1. 打开域名 502 / 1033 错误**
- 隧道没连上：看 `docker compose logs tunnel` 是否有 `Registered tunnel connection`。
- Public Hostname 的 Service 写错：必须是 `web:8000`（容器名），不是 `localhost:8000`。

**2. 页面能开但接口报错**
- 多半是行情上游（新浪/腾讯/东财）在该机器网络下不可达：在服务器执行
  `curl -s -m 8 https://qt.gtimg.cn/q=sh600519 | head -c 120` 自测。

**3. 想换回公网 IP + Caddy 自动 HTTPS**
- 删掉 `.env` 里的 `TUNNEL_TOKEN`，域名 A 记录指向服务器 IP，再执行
  `sudo bash deploy/deploy.sh 你的域名`，脚本会重新启用 Caddy。

**4. 访问速度**
- Cloudflare 免费线路在大陆时快时慢（视边缘节点与线路而定），适合个人使用与演示；
  若要做面向国内用户的正式产品，建议备案后使用国内节点，或选腾讯云/阿里云香港的轻量服务器（自带公网 IP）。

**5. 同一域名多个服务**
- 在同一个隧道的 Public Hostname 里继续添加子域名（如 `api.xxx.cn` → `web:8000`），
  无需新增 token。
