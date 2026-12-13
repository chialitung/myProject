# 发布规则

**只交付通用程序，不交付正在使用的看板。** 无论仓库是否公开，都从目标仓库最新的 `main` 独立克隆。保留它的历史和 `LICENSE`。不要在日常工作目录直接推送，也不要合并、复制或迁移其他仓库的 Git 历史。`.gitignore` 不会清除已跟踪的文件或旧提交。

## 交付范围

- **运行所需**：`app/` 和 `migrations/` 内清单列明的程序、页面、模板和迁移文件，加上 `start-linux.sh`、`start-windows.bat`、`start_board.py`、`requirements.lock`。保留第三方文件自带的许可声明。
- **仓库另附**：`README.md`、`交付清单.md`、本规则、`verify_release.py`、`.gitignore`、`.gitattributes` 和远程原有的 `LICENSE`。
- **仅留本机**：历史版本、`.archive/`、业务文档及指引、真实 JSON、数据库及其旁文件、备份、报表、邮件、收件人、环境变量文件、密钥、运维配置、日志、开发测试目录和缓存。不要上传整个目录、压缩包或真实界面截图，也不要把业务细节写进提交说明。

`python3 -I -B verify_release.py --list` 打印完整的 60 个路径。新增一个程序文件也要先审查用途和内容，再同步修改脚本内的 `GROUPS`、`.gitignore` 和本文计数。禁止用通配符放行整棵目录或强制添加文件。普通运行不需要 Git 或核验脚本。

## 一次发布

以下示例在 Linux 的 Bash 中执行，要求 Python 3.12 或 3.13、Git。先确认仓库所有者、可见性、许可和本次可公开范围。只在可信、已审阅的脚本上执行核验；它本身不联网，不暂存、提交或推送。

1. 在程序根目录运行 `python3 -I -B verify_release.py --files`。这一步只查清单内的本地文件，允许缺少由目标仓库提供的 `LICENSE`。使用独立空库和合成记录测试启动、保存、重启、页面及迁移；不接入真实邮箱、模型或现有数据库。
2. 将 `REPO_URL` 设为已核对、不含令牌的目标仓库地址。下列代码把清单文件复制到**全新的临时克隆**，不修改原工作目录。若远程出现未知文件、链接、冲突或非预期更改，停止并检查；不要自动删除。

```bash
set -euo pipefail
: "${REPO_URL:?请先设置目标仓库地址}"
src=$PWD
python3 -I -B verify_release.py --files
mapfile -t files < <(python3 -I -B verify_release.py --list)
test "${#files[@]}" -eq 60
dst=$(mktemp -d)
printf '独立发布目录：%s\n' "$dst"
git clone --no-tags --single-branch --branch main -- "$REPO_URL" "$dst"
cd "$dst"
test -z "$(git status --porcelain)"
test -z "$(git ls-files --stage | grep -vE '^100(644|755) ' || true)"
for path in "${files[@]}"; do
  if [[ "$path" != LICENSE ]]; then
    install -Dm644 -- "$src/$path" "$path"
  fi
done
chmod 755 start-linux.sh
git add -- "${files[@]}"
git update-index --chmod=+x -- start-linux.sh
python3 -I -B verify_release.py --staged
git diff --cached --stat
git diff --cached
```

3. 逐项检查差异，特别留意新增地址、业务名称、样例内容、外部请求、依赖来源与授权。脚本校验**实际暂存内容**，拒绝额外或缺失文件、链接、异常权限、已知敏感格式及许可变化。它不能识别所有秘密或判断业务内容能否公开。核验失败就停止，不要绕过检查。无差异则无需发布。
4. 仅在独立克隆中配置公开提交名和 GitHub 提供的 `users.noreply.github.com` 邮箱。把通过审阅的差异提交为一个普通提交。运行 `git fetch --no-tags origin main`，再执行 `python3 -I -B verify_release.py --head`。它读取实际提交，要求唯一父提交为本地最新的 `origin/main`，并复核署名和说明。若远程已变化，从最新主线重新制作候选。
5. 确认目标、权限及审批后，只推送检查输出中的**完整提交哈希**到目标分支，例如 `git push --no-follow-tags origin "$REVIEWED_SHA:refs/heads/main"`，其中 `REVIEWED_SHA` 必须是刚核验的哈希。仓库要求评审时走独立分支和合并请求，不绕过分支保护。禁止强推、镜像推送、批量推送分支或标签。最后核对远程提交与文件列表，并用全新克隆做空库启动验收。

## 异常处理

发现密钥或真实数据混入，在发布前丢弃候选并重新准备。若已经外泄，立即限制访问、撤销或轮换相关凭据并通知负责人；删除最新文件不能抹去历史。普通版本回退用新的修复或还原提交，先备份用户数据并确认数据库兼容，不覆盖现有库，不重写远程历史。
