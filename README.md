# 通用 AI 專案腳手架

用一個指令產生新專案。每個專案都拿到同一個小核心，其餘功能按需要勾選，之後也能加減。範本改版時，可以把更新帶進已經在跑的專案，而且不會動到你自己寫的檔案。

```mermaid
flowchart LR
    S["腳手架<br/>核心 + 8 個模組"] -->|copier copy| P["新專案"]
    S -->|"改版後 copier update"| P
    P --> V["make verify"]
    V -->|"沒接測試、測試是空的、檢查失敗"| F["失敗，並說明怎麼修"]
    V -->|"真的檢查過而且通過"| OK["PASS at 版本號"]
```

## 開始一個新專案

需要 git、make、Python 3.11 以上，以及 [uv](https://docs.astral.sh/uv/)（用來執行 Copier）。

```bash
uvx copier copy gh:0x2633/project-with-ai-scaffold ~/Repos/my-project
cd ~/Repos/my-project
git init -b main && git add -A && git commit -m "Start from the scaffold"
make doctor     # 還缺什麼
make setup      # 安裝 lint 與測試工具（純文件專案不需要）
make verify     # 寫出第一個測試之前會失敗，這是刻意的
```

`gh:0x2633/project-with-ai-scaffold` 就是這個 GitHub repo，不必先下載。Copier 會取用最新的版本標籤，並把來源記在專案的 `.copier-answers.yml`，更新時靠它找到新版本。

接著填寫 `docs/brief.md`（這個專案是什麼、不做什麼），並確認 `mk/project.mk` 裡的指令符合你的專案。Python、Node、Go、Rust、Flutter 會先填好常用指令。Python 專案另附 `pyproject.toml`；其他語言請先用自己的工具建立專案檔（例如 `npm init -y`、`go mod init`），少了它 `make doctor` 會指出來並告訴你指令。語言選「其他」時，請自己填 lint 與測試指令，並在 `project.toml` 的 `source_extensions` 寫上程式檔的副檔名（例如 `[".java"]`），沒填之前 lint 會失敗。純文件專案不必寫測試，已附上原因並改為檢查連結。

## 核心有什麼

判斷標準只有一條：**拿掉它，每一種專案都會受損，才算核心。** 只選核心時，產生的專案有 27 個檔案（三種 AI 工具都選的情況）。

| 每個專案都需要 | 由什麼負責 |
| --- | --- |
| AI 知道這是什麼專案、有哪些規則 | `AGENTS.md`、`docs/brief.md` |
| 工作做到一半，換一個人或 AI 能接手 | `docs/tasks/`、`make status` |
| 知道當初為什麼這樣決定 | `docs/adr/` |
| 「完成」有證據 | `make verify` |
| 擋下救不回來的操作 | `scripts/guard_bash.py` |
| 知道環境少了什麼 | `make doctor` |

## 可選模組

| 模組 | 什麼時候打開 | 需要 |
| --- | --- | --- |
| `security` | 有程式碼或相依套件，要掃描金鑰、漏洞與危險寫法 | gitleaks、osv-scanner、semgrep |
| `release` | 別人會拿到你的版本號 | `security`、GitHub |
| `github` | 用 GitHub issue 與 CI | gh |
| `review` | 想在寫程式前審規格、合併前審變更 | |
| `sprint` | 分批工作，並需要人工測試清單 | |
| `inception` | 產品點子還沒確定值得做 | |
| `agent-ops` | 常派工給子代理，或工作長到會壓縮對話 | |
| `cloud-firebase` | 用 Firebase 或 Google Cloud | |

每個模組的用途、何時該關掉，寫在 `template/docs/modules/<模組>.md`。

## 更新與加減模組

在專案裡先提交所有變更，再執行：

```bash
uvx copier update                                        # 帶入腳手架的新版本
uvx copier update --data 'modules=["security","github"]' # 改成這兩個模組（寫完整清單）
```

專案若是從電腦上的腳手架資料夾產生的，請先把 `.copier-answers.yml` 的 `_src_path` 改成 `gh:0x2633/project-with-ai-scaffold` 並提交，之後就會從 GitHub 更新。

下表是更新時誰說了算：

| 檔案 | 更新時 |
| --- | --- |
| `README.md`、`pyproject.toml`、`docs/brief.md`、`mk/project.mk`、`.env.example`、`VERSION`、`CHANGELOG.md`、`security/*.toml` 等 | 建立後完全不碰 |
| 你的任務檔、ADR、程式碼 | 腳手架沒有這些檔案，不會碰 |
| `AGENTS.md`、`project.toml`、`Makefile`、`scripts/` 等 | 合併。兩邊改到同一段時留下 `<<<<<<<` 標記，由你決定 |

移除模組時，若你改過該模組的檔案，請先看 `git diff` 再提交。

## 從舊的 `project_template` 搬過來

| 舊 | 新 |
| --- | --- |
| `docs/requirements.md` 的 `§4.N` 章節 | `docs/tasks/NNNN-名稱.md`，一件工作一個檔案，不同分支不會撞在一起 |
| `scripts/init_project.py`、`TEMPLATE_GUIDE.md` | Copier 的問答與這份 README |
| `check_spec.py`、`agent_status.py` | `scripts/tasks.py`（`make tasks-check`、`make status`） |
| `gen_test_checklist.py` | `gen_checklist.py`（`sprint` 模組） |
| `docs/agents/delivery-pipeline.md` | `.agents/skills/deliver/` |
| `docs/agents/sprint-release.md` | `docs/modules/release.md`、`docs/modules/sprint.md` |
| `docs/agents/testing.md`、`domain.md`、`delivery-log.md` | 不搬。測試做法由專案自己定，交付紀錄改寫在任務檔的 Evidence |
| `docs/architecture.md`、`docs/deploy.md`、`CONTRIBUTING.md` | 不搬。空白範本不會幫到專案，需要時再寫 |
| ADR 0001、`docs/project-lifecycle.html` | 不搬，內容描述的是舊架構 |
| 專案裡的 `scripts/tests/` | 留在這個 repo 的 `tests/`，不再放進每個專案 |

既有專案要套用時，請開新分支再執行 `copier copy`。遇到同名檔案，Copier 會逐一詢問是否覆蓋。

## 修改腳手架本身

```bash
git clone https://github.com/0x2633/project-with-ai-scaffold.git && cd project-with-ai-scaffold
python3 -m unittest discover -s tests     # 需要 copier 在 PATH；約一分半鐘
git tag vX.Y.Z                            # 專案只會更新到有標籤的版本
git push origin main vX.Y.Z               # 標籤要推上去，專案才看得到
```

- `copier.yml`：問題、哪些檔案屬於哪個模組、更新時不碰哪些檔案。
- `template/`：會產生到專案裡的內容，`.jinja` 結尾的檔案會先代入答案。
- `tests/`：真的產生專案再檢查，包括每個模組單獨打開、全開再各關一個、建立後更新，以及第一次發版。

## 已知限制

- `make verify` 只能確認指令真的執行、而且不是空的。測試寫得好不好，仍要靠審查。
- Node 專案沒有宣告 lint 工具時，`npm run` 仍可能用到電腦上全域安裝的版本。Python 專案已排除這種情況。
- 防護腳本擋的是常見的誤操作，不能當成安全隔離。
- Semgrep 不掃描 `.ipynb`。

## 授權

腳手架以 [MIT License](LICENSE) 釋出。`LICENSE` 不會複製到產生的專案，專案自己的程式碼要用什麼授權由你決定。
