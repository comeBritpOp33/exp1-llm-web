# 实验一　大模型网页：通用对话与降级设计

课程《大模型网页》实验一的实现与运行记录。

## 目录

```
prototype/
  backend/
    main.py           # FastAPI 入口：/api/llm/status、/api/llm/test、/api/learn、/api/chat、/api/metrics、/api/config/provider
    llm_gateway.py    # 多供应商网关：供应商预设表 + .env 读取 + chat() 返回 str | None
    orchestrator.py   # 编排层：answer() 带降级，tutor() 导师对话，set_provider() 即时切换
    rule_engine.py    # 无模型时的规则引擎（离线可用）
    requirements.txt
    .env.example
  frontend-react/
    src/App.jsx                     # 挂载入口：供应商下拉、模型徽标、调用观测条
    src/components/FreeChat.jsx     # 自由问答弹窗
    src/api.js                      # api(path, method, body)
```

## 运行

```bash
# 1) 本地 OpenAI 兼容模型（可选，也可换成云端 Key）
python lm_server.py --port 8080

# 2) 后端
cd prototype/backend
pip install -r requirements.txt
uvicorn main:app --host 127.0.0.1 --port 8000

# 3) 前端
cd prototype/frontend-react
pnpm install && pnpm build
cp -r dist/* ../backend/static/
# 打开 http://127.0.0.1:8000/app/
```

## 降级行为

`llm_gateway.chat()` 在任何失败（未配置 / 网络异常 / 429 / 超时）时返回 `None`，
`orchestrator.answer()` 随即切到规则引擎，返回体保留 `source=rule` 与 `model=rule-engine`，
接口始终 200，不向前端抛 500。
