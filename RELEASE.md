# 发布规则

**只交付通用程序，不交付正在使用的看板。** 无论仓库是否公开，都从目标仓库最新的 `main` 独立克隆。保留它的历史和 `LICENSE`。不要在日常工作目录直接推送，也不要合并、复制或迁移其他仓库的 Git 历史。`.gitignore` 不会清除已跟踪的文件或旧提交。

## 交付范围

- **运行所需**：`app/` 和 `migrations/` 内清单列明的程序、页面、模板和迁移文件，加上 `start-linux.sh`、`start-windows.bat`、`start_board.py`、`requirements.lock`、`requirements-vector.lock`、`update_core.py`，以及与这些文件相符的 `release-update.json`。保留第三方文件自带的许可声明。
- `requirements-vector.lock` 只锁定可选的本地语义向量工作进程依赖；主程序默认不安装这些组件。模型文件、向量环境和离线 wheelhouse 不进入交付包。
- **仓库另附**：`README.md`、`交付清单.md`、本规则、`verify_release.py`、`make_update_manifest.py`、`.gitignore`、`.gitattributes` 和远程原有的 `LICENSE`。
- **仅留本机**：历史版本、`.archive/`、`.tm-board-update/`、签名私钥、业务文档及指引、真实 JSON、数据库及其旁文件、备份、报表、邮件、收件人、环境变量文件、密钥、运维配置、日志、开发测试目录和缓存。不要上传整个目录、压缩包或真实界面截图，也不要把业务细节写进提交说明。

`python3 -I -B verify_release.py --list` 打印完整的 128 个路径。新增一个程序文件也要先审查用途和内容，再同步修改脚本内的 `GROUPS`、`.gitignore` 和本文计数。禁止用通配符放行整棵目录或强制添加文件。普通运行不需要 Git 或核验脚本。

## 签名基线与增量发布

**0.2.0 是首个带更新入口和签名基线的完整版本。** 旧版用户须手动换包一次，详见[交付清单](交付清单.md)。软件更新只读取固定仓库 `chialitung/myProject` 的 `main` 分支，清单和程序须在同一个提交中发布；仅打标签、上传附件或只修改远程代码都不能交付可用增量。不要把日常开发提交逐个推到这条分支。

- **按文件增量**：检查时只取签名清单，确认后复核清单并下载新增或内容变化的完整文件，逐个核验 SHA-256 和字节数。只变动 `app/static/` 下的 HTML、CSS、JS 可热更新；同批出现可增量安装的其他 `app/` 程序变更则整批暂存，用启动脚本重启后生效。
- **完整换包**：依赖锁、数据库迁移、启动器（含 `app/__main__.py`）或 `update_core.py` 有变化，移除原文件（含重命名），或缺少可信本地签名基线。发现签名不匹配时先核实来源，不能改用未签名增量。Git 开发树仅能检查，禁止原位自更新。
- **范围**：本版对 119 个运行文件签名，不含说明、发布工具、Git 元文件和签名清单本身。清单中的 `files` 按相对路径记录 `sha256` 和 `size`；仅 Windows BAT 的 CRLF 规范成 LF 后计算，其他运行文件必须使用 LF。文档或工具单独变动时不提高程序版本，也不必重签。
- **信任根**：从独立、可信来源取得首包及核对发布者；首包内置公钥不能替代对首包来源的验证。私钥须由发布者在项目目录之外保管、限制为本人可读（Linux 权限 0600），不写入仓库、包、命令正文、日志或聊天。工具只调用本机 OpenSSL 签名，不生成、复制或上传私钥。更换信任根必须另行安全分发完整包。

### 生成与复核

在受信任的 Linux 发布机先**人工审阅**本地工具、更新器和完整程序差异，确认测试通过。使用 Python 3.12 或 3.13 及 OpenSSL。将 `SIGNING_KEY` 设为与 `update_core.py` 公钥配对的现有 RSA 私钥**绝对路径**；变量只存路径，不存私钥内容。首次签名示例：

```bash
set -euo pipefail
: "${SIGNING_KEY:?须设置项目外签名私钥的绝对路径}"
python3 -I -B make_update_manifest.py --version 0.2.0 --key "$SIGNING_KEY"
python3 -I -B verify_release.py --files
```

工具按精确允许清单生成 `manifest = {version, files}`，将键排序、分隔符设为逗号和冒号、不带空白并使用 ASCII 转义，按 RSA PKCS#1 v1.5 / SHA-256 签名。仅当本版更新器能验证签名时才替换根目录 `release-update.json`，文件包含 `manifest` 和 Base64 编码的 `signature`。任一运行文件再变动，必须重新审阅、签名及核验。签名不是内容审核，也不自动发布。

**演练 0.2.1**：先在隔离测试副本用临时密钥及配套的测试公钥制作 0.2.0 完整安装，另从它复制候选目录并只改一处 `app/static/css/settings-update.css`。用同一对测试密钥运行上面的命令并把版本改为 `0.2.1`。用本地测试替身模拟固定源，确认只请求清单和这一份 CSS，刷新后显示新版本，其他程序文件和数据库不变。再分别验证篡改清单、文件哈希错误、后端暂存与重启、依赖变化要求手动换包。测试密钥、样例包和演练用版本不得发布。正式候选使用正式签名密钥，三段数字版本号须高于已发版本，不能复用旧版本号替换程序。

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
test "${#files[@]}" -eq 128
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

3. 逐项检查差异，特别留意新增地址、业务名称、样例内容、外部请求、依赖来源与授权。脚本校验**实际暂存内容**与签名是否一致，拒绝额外或缺失文件、链接、异常权限、已知敏感格式、许可变化或签名清单变更而版本未递增。它不能识别所有秘密或判断业务内容能否公开。核验失败就停止，不要绕过检查。无差异则无需发布。
4. 仅在独立克隆中配置公开提交名和 GitHub 提供的 `users.noreply.github.com` 邮箱。把通过审阅的差异提交为一个普通提交。运行 `git fetch --no-tags origin main`，再执行 `python3 -I -B verify_release.py --head`。它读取实际提交，要求唯一父提交为本地最新的 `origin/main`，并复核署名和说明。若远程已变化，从最新主线重新制作候选。
5. 确认目标、权限及审批后，只推送检查输出中的**完整提交哈希**到目标分支，例如 `git push --no-follow-tags origin "$REVIEWED_SHA:refs/heads/main"`，其中 `REVIEWED_SHA` 必须是刚核验的哈希。仓库要求评审时走独立分支和合并请求，不绕过分支保护。禁止强推、镜像推送、批量推送分支或标签。最后核对远程提交与文件列表，并用全新克隆做空库启动验收。

## 异常处理

发现密钥或真实数据混入，在发布前丢弃候选并重新准备。若已经外泄，立即限制访问、撤销或轮换相关凭据并通知负责人；删除最新文件不能抹去历史。普通版本回退用新的修复或还原提交，先备份用户数据并确认数据库兼容，不覆盖现有库，不重写远程历史。
