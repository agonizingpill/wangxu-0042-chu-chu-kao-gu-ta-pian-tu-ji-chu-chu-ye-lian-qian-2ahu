# 出处 · 考古拓片图记出处页联签

北岸档案站和页岩博物馆共同整理带印记的合成拓片。现场保全员原先见到图样才反查出土方格，拓片柜号和原印记封条分在两个表里，收录方也难核对来源签章。本项目针对已登记的出土资料做图记判别和出处页联签。

```sh
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl http://127.0.0.1:18621/health
```

网关 18621、API 19621、数据库 18121。查看 `GET /openapi.json`，用 `POST /auth/login` 换取 Bearer token。管理员 `admin/admin-wangxu-demo` 登馆际来源、出土地格和标签库，接收端会签。值班员 `operator/operator-wangxu-demo` 登交接、拓片、挂保全凭据并作来源签。只读 `viewer/viewer-wangxu-demo` 查两地封页与判别。

1. 08:50 北岸发掘 `SITE-N12/GRID-C7` 登记原件 `STAMP-N7` 与封签 `SEAL-N7`。
2. 09:10 北岸档案提交同格同原件的柜交接 `GO-N7`。若把南岭印记或错误封签带入，登记会拒绝。
3. 记录拓片 `PHOTO-N7` 摘要及 13 笔画、0.84 圆度、6.3 mm 间距、1 分叉，派 worker 评级。
4. LDA 以本发掘的 24 份示例项目进行三类区分。当前图记以两维判别坐标归到环形类。结果与原件已登记类不相容则拒签。
5. 把拓片挂到实际方格交接凭据。若暂无交接可以留判别结果，但不能进入联签。
6. 来源馆先签，接收馆再按自己的角色与凭据签入出处页。签出后原件封条、交接编号、分类输入摘要和两馆身份可核读。

分类输入来自归档描述符，拓片图像仍在外部证据柜。模型提供匹配情况，签发要求地格、保全和两馆分别核查均成立。5 服务是 Python 3.11/FastAPI、PostgreSQL、Redis、worker、Nginx。业务在 `backend/domain`，数据定义在 `backend/migrations`，种子用 `backend/scripts/seed_demo.py`。角色见 `001_core.sql`，类别见 `excavation_registry.py`、`010_excavation_seals.sql` 与 `020_rubbing_descriptors.sql`，联签角色见 `030_joint_provenance.sql` 及 `joint_routes.py`。

## 残边拓片范围判别与单项复量

边缘残缺的拓片无法报单点读数，初测只按笔画、圆度、间距、分叉四项报读数区间（`PUT /rubbings/{code}/edge-assessment`），并随单记录每项复量工时。

- **原门槛**取同发掘、同原件类别的参照描述符在每项量上的观测包络（最小/最大值）。区间内每种取值都落在包络内才可进入联签（`eligible`）。
- 有区间越界时，只在“区间内仍有部分取值能过门槛”的项里选复量对象：先按过关读数占原范围的比例降序，比例相同再按复量工时升序，至多派一项（`remeasuring`），worker 只开一张复量工单，重试（`POST .../remeasure/retry`）不重复开单。
- 若所有越界项都没有任何取值能过门槛，则单项复量无意义，直接转人工（`manual`）。
- 复量读数经 `POST .../remeasure` 回报后，把该区间替换为单点，连同其余三项区间按**初次判别时固化的同一参照门槛**重判；点值越界或仍有其他区间不过，一律转人工。
- 判别离开初测后再送达的初测记录不作数，接口返回 409 并写入 `stale` 判别日志，不覆盖原区间。
- `GET /rubbings/{code}/edge-assessment` 可查选了哪项、为什么选（含全部候选项的占比/工时排序与可过关窗口）、复量工单状态、量出什么值以及完整判别日志。表结构见 `040_edge_assessments.sql`，纯决策规则在 `edge_decision.py`（无数据库依赖，可独立单测）。

本地安装依赖并配置数据库、Redis、JWT，在 `backend` 运行 `uvicorn main:app` 及 `python -m core.queue_worker`。测试用 `python -m pytest tests`（决策与状态机测试使用内存假连接，无需起数据库）。许可证见 [LICENSE](LICENSE)。
