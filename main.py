from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import Column, Integer, String, create_engine, text
from sqlalchemy.orm import declarative_base, sessionmaker
from datetime import datetime, date
import os, shutil

app = FastAPI(title="Fixture Management API (Life Tracking, Auto-Migrate)", version="1.4.0")

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Static hosting
os.makedirs("web", exist_ok=True)
os.makedirs("uploads", exist_ok=True)
app.mount("/app", StaticFiles(directory="web"), name="web")
app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse(url="/app/index.html")


# DB setup
engine = create_engine("sqlite:///./fixtures.db", connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()


# ---- Models ----
class UserDB(Base):
    __tablename__ = "users"
    id = Column(String, primary_key=True, index=True)
    password = Column(String, nullable=False)
    email = Column(String, default="")
    role = Column(String, default="user")  # 'user' | 'admin'


class FixtureDB(Base):
    __tablename__ = "fixtures"
    id = Column(String, primary_key=True, index=True)
    name = Column(String, nullable=False)
    model = Column(String, nullable=False)
    loc = Column(String, nullable=False)
    status = Column(String, default="active")
    used = Column(Integer, default=0)
    cycle = Column(Integer, default=100)
    owner = Column(String, default="")
    maxOpen = Column(Integer)
    life_type = Column(String, default="count")
    life_value = Column(Integer, default=0)
    first_use_date = Column(String, default="")
    last_use_date = Column(String, default="")
    failure_count = Column(Integer, default=0)


class ReceiptDB(Base):
    __tablename__ = "receipts"
    id = Column(Integer, primary_key=True, autoincrement=True)
    dt = Column(String, nullable=False)
    fixture = Column(String, nullable=False)
    lot = Column(String, nullable=False)
    qty = Column(Integer, nullable=False)


class ReturnDB(Base):
    __tablename__ = "returns"
    id = Column(Integer, primary_key=True, autoincrement=True)
    dt = Column(String, nullable=False)
    fixture = Column(String, nullable=False)
    lot = Column(String, nullable=False)
    qty = Column(Integer, nullable=False)


class LogDB(Base):
    __tablename__ = "logs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    date = Column(String, nullable=False)
    fixture = Column(String, nullable=False)
    loc = Column(String, default="")
    qty = Column(Integer, nullable=False)
    type = Column(String, nullable=False)  # 'use' | 'replace'
    note = Column(String, default="")


class ScrapDB(Base):
    __tablename__ = "scraps"
    id = Column(Integer, primary_key=True, autoincrement=True)
    dt = Column(String, nullable=False)
    fixture = Column(String, nullable=False)
    reason = Column(String, default="")
    env = Column(String, default="")
    photo = Column(String, default="")
    life_ok = Column(String, default="")  # 'ok' | 'insufficient'


# Create tables if not exist
Base.metadata.create_all(bind=engine)

# ---- Auto-migration for missing columns (SQLite) ----
from sqlalchemy import text as sqltext


def ensure_columns(table, expected):
    with engine.begin() as conn:
        cols = conn.execute(sqltext(f"PRAGMA table_info({table});")).fetchall()
        existing = {c[1] for c in cols}
        for name, sql_type, default_sql in expected:
            if name not in existing:
                ddl = f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}"
                if default_sql is not None:
                    ddl += f" DEFAULT {default_sql}"
                conn.execute(sqltext(ddl))


ensure_columns("fixtures", [
    ("life_type", "TEXT", "'count'"),
    ("life_value", "INTEGER", "0"),
    ("first_use_date", "TEXT", "''"),
    ("last_use_date", "TEXT", "''"),
    ("failure_count", "INTEGER", "0"),
])


# ---- Schemas ----
class UserIn(BaseModel):
    id: str
    password: str
    email: str = ""
    role: str = "user"


class UserUpdate(BaseModel):
    old_password: str
    new_password: str
    email: str = ""


class FixtureIn(BaseModel):
    id: str
    name: str
    model: str
    loc: str
    status: str = "active"
    used: int = 0
    cycle: int = 100
    owner: str = ""
    maxOpen: int | None = None
    life_type: str = "count"
    life_value: int = 0
    first_use_date: str = ""
    last_use_date: str = ""
    failure_count: int = 0


class ReceiptIn(BaseModel):
    dt: str
    fixture: str
    lot: str
    qty: int


class ReturnIn(BaseModel):
    dt: str
    fixture: str
    lot: str
    qty: int


class LogIn(BaseModel):
    date: str
    fixture: str
    loc: str = ""
    qty: int
    type: str
    note: str = ""


class ScrapIn(BaseModel):
    dt: str
    fixture: str
    reason: str = ""
    env: str = ""
    photo: str = ""
    life_ok: str = ""


# ---- Helpers ----
def row_to_dict(row):
    return {k: v for k, v in vars(row).items() if not k.startswith("_sa_")}


def life_status(f: FixtureDB):
    """計算治具壽命狀態"""
    if (f.life_type or "count") == "days":
        if not f.first_use_date or not f.last_use_date:
            return (False, "未開始使用", 0)
        try:
            from datetime import datetime as _dt
            d0 = _dt.fromisoformat(f.first_use_date).date()
            d1 = _dt.fromisoformat(f.last_use_date).date()
        except Exception:
            return (False, "日期格式錯誤", 0)
        days = (d1 - d0).days + 1
        if f.life_value and days < f.life_value:
            return (False, f"壽命未達預設值({days}/{f.life_value} 天)", days)
        return (True, f"達標({days} 天)", days)
    else:
        cnt = int(f.used or 0)
        if f.life_value and cnt < f.life_value:
            return (False, f"壽命未達預設值({cnt}/{f.life_value} 次)", cnt)
        return (True, f"達標({cnt} 次)", cnt)


# ---- Endpoints ----

# ==== 帳戶管理 API ====
@app.get("/users")
def list_users():
    """列出所有帳戶(不包含密碼)"""
    with SessionLocal() as s:
        users = s.query(UserDB).all()
        return [{"id": u.id, "email": u.email, "role": u.role} for u in users]


@app.post("/users")
def create_user(data: UserIn):
    """新增帳戶"""
    with SessionLocal() as s:
        if s.get(UserDB, data.id):
            raise HTTPException(status_code=409, detail="帳號已存在")
        # 簡單密碼處理(實際應使用 bcrypt 等加密)
        s.add(UserDB(id=data.id, password=data.password, email=data.email, role=data.role))
        s.commit()
        return {"ok": True, "message": "帳戶新增成功"}


@app.put("/users/{user_id}")
def update_user(user_id: str, data: UserUpdate):
    """修改密碼和 Email"""
    with SessionLocal() as s:
        user = s.get(UserDB, user_id)
        if not user:
            raise HTTPException(status_code=404, detail="帳號不存在")
        if user.password != data.old_password:
            raise HTTPException(status_code=401, detail="現行密碼錯誤")
        user.password = data.new_password
        if data.email:
            user.email = data.email
        s.commit()
        return {"ok": True, "message": "密碼修改成功"}


@app.delete("/users/{user_id}")
def delete_user(user_id: str, password: str):
    """刪除帳戶"""
    with SessionLocal() as s:
        user = s.get(UserDB, user_id)
        if not user:
            raise HTTPException(status_code=404, detail="帳號不存在")
        if user.password != password:
            raise HTTPException(status_code=401, detail="密碼錯誤")
        s.delete(user)
        s.commit()
        return {"ok": True, "message": "帳戶已刪除"}


@app.post("/login")
def login(id: str, password: str):
    """登入驗證"""
    with SessionLocal() as s:
        user = s.get(UserDB, id)
        if not user or user.password != password:
            raise HTTPException(status_code=401, detail="帳號或密碼錯誤")
        return {"ok": True, "user": {"id": user.id, "email": user.email, "role": user.role}}


@app.get("/fixtures")
def list_fixtures():
    with SessionLocal() as s:
        rows = s.query(FixtureDB).all()
        out = []
        for r in rows:
            ok, note, _ = life_status(r)
            d = row_to_dict(r)
            d.update({"life_ok": ok, "life_note": note})
            out.append(d)
        return out


@app.post("/fixtures")
def create_fixture(data: FixtureIn):
    with SessionLocal() as s:
        if s.get(FixtureDB, data.id):
            raise HTTPException(status_code=409, detail="ID exists")
        s.add(FixtureDB(**data.model_dump()));
        s.commit()
        return {"ok": True}


@app.put("/fixtures/{fid}")
def update_fixture(fid: str, data: FixtureIn):
    with SessionLocal() as s:
        row = s.get(FixtureDB, fid)
        if not row: raise HTTPException(status_code=404, detail="Not found")
        for k, v in data.model_dump().items():
            setattr(row, k, v)
        s.commit()
        return {"ok": True}


@app.delete("/fixtures/{fid}")
def delete_fixture(fid: str):
    with SessionLocal() as s:
        row = s.get(FixtureDB, fid)
        if not row: raise HTTPException(status_code=404, detail="Not found")
        s.delete(row);
        s.commit()
        return {"ok": True}


@app.get("/receipts")
def list_receipts():
    with SessionLocal() as s:
        return [row_to_dict(x) for x in s.query(ReceiptDB).all()]


@app.post("/receipts")
def create_receipt(data: ReceiptIn):
    with SessionLocal() as s:
        s.add(ReceiptDB(**data.model_dump()));
        s.commit()
        return {"ok": True}


@app.delete("/receipts/{rid}")
def delete_receipt(rid: int):
    with SessionLocal() as s:
        x = s.get(ReceiptDB, rid)
        if not x: raise HTTPException(status_code=404, detail="Not found")
        s.delete(x);
        s.commit()
        return {"ok": True}


@app.get("/returns")
def list_returns():
    with SessionLocal() as s:
        return [row_to_dict(x) for x in s.query(ReturnDB).all()]


@app.post("/returns")
def create_return(data: ReturnIn):
    with SessionLocal() as s:
        s.add(ReturnDB(**data.model_dump()));
        s.commit()
        return {"ok": True}


@app.delete("/returns/{rid}")
def delete_return(rid: int):
    with SessionLocal() as s:
        x = s.get(ReturnDB, rid)
        if not x: raise HTTPException(status_code=404, detail="Not found")
        s.delete(x);
        s.commit()
        return {"ok": True}


@app.get("/logs")
def list_logs():
    with SessionLocal() as s:
        return [row_to_dict(x) for x in s.query(LogDB).all()]


@app.post("/logs")
def create_log(data: LogIn):
    with SessionLocal() as s:
        r = LogDB(**data.model_dump())
        s.add(r)
        if r.type == "use":
            fx = s.get(FixtureDB, r.fixture)
            if fx:
                fx.used = int(fx.used or 0) + int(r.qty or 0)
                try:
                    d = datetime.fromisoformat(r.date).date()
                except Exception:
                    d = date.today()
                if not fx.first_use_date:
                    fx.first_use_date = d.isoformat()
                fx.last_use_date = d.isoformat()
        s.commit()
        return {"ok": True}


@app.delete("/logs/{lid}")
def delete_log(lid: int):
    with SessionLocal() as s:
        x = s.get(LogDB, lid)
        if not x: raise HTTPException(status_code=404, detail="Not found")
        s.delete(x);
        s.commit()
        return {"ok": True}


@app.post("/upload")
def upload_photo(file: UploadFile = File(...)):
    filename = datetime.now().strftime("%Y%m%d%H%M%S_") + file.filename.replace(" ", "_")
    path = os.path.join("uploads", filename)
    with open(path, "wb") as f:
        shutil.copyfileobj(file.file, f)
    return {"path": "/uploads/" + filename}


@app.get("/scraps")
def list_scraps():
    with SessionLocal() as s:
        return [row_to_dict(x) for x in s.query(ScrapDB).all()]


@app.post("/scraps")
def create_scrap(data: ScrapIn):
    with SessionLocal() as s:
        fx = s.get(FixtureDB, data.fixture)
        life_ok = data.life_ok
        if fx and not life_ok:
            ok, _, _ = life_status(fx)
            life_ok = "ok" if ok else "insufficient"
        row = ScrapDB(dt=data.dt, fixture=data.fixture, reason=data.reason,
                      env=data.env, photo=data.photo or "", life_ok=life_ok or "")
        if fx and life_ok == "insufficient":
            fx.failure_count = int(fx.failure_count or 0) + 1
        s.add(row);
        s.commit()
        return {"ok": True}


@app.delete("/scraps/{sid}")
def delete_scrap(sid: int):
    with SessionLocal() as s:
        x = s.get(ScrapDB, sid)
        if not x: raise HTTPException(status_code=404, detail="Not found")
        s.delete(x);
        s.commit()
        return {"ok": True}


# ---- 新增:治具情況統計 API ----

@app.get("/analytics")
def analytics():
    """
    返回治具壽命達成率分析
    - total: 總治具數量
    - failing: 壽命未達標的治具數量
    - ratio: 未達標比例
    - not_durable: 未達標治具ID列表
    """
    with SessionLocal() as s:
        fixtures = s.query(FixtureDB).all()
        total = len(fixtures)
        failing = 0
        not_durable = []
        for f in fixtures:
            ok, _, _ = life_status(f)
            # 只有設定了 life_value 且未達標的才計入
            if f.life_value and not ok:
                failing += 1
                not_durable.append(f.id)
        ratio = (failing / total) if total else 0.0
        return {
            "total": total,
            "failing": failing,
            "ratio": ratio,
            "not_durable": not_durable
        }


@app.get("/alerts")
def alerts():
    """
    返回需要關注的機種警報
    - flagged_models: 失效次數 >= 2 的機種列表
    - detail: 各機種的失效次數統計
    """
    from collections import defaultdict
    with SessionLocal() as s:
        fixtures = s.query(FixtureDB).all()
        model_bad = defaultdict(int)
        for f in fixtures:
            # 統計每個機種的失效次數
            if int(f.failure_count or 0) >= 1 and f.model:
                model_bad[f.model] += int(f.failure_count or 0)
        # 失效次數 >= 2 的機種標記為需關注
        flagged = [m for m, c in model_bad.items() if c >= 2]
        return {
            "flagged_models": flagged,
            "detail": dict(model_bad)
        }


@app.get("/stats/summary")
def stats_summary():
    """
    返回統計頁面所需的彙總數據
    - total_fixtures: 總治具數
    - active_fixtures: 正常使用中的治具數
    - under_lifespan: 壽命未達標的治具數
    - need_replacement: 即將需要更換的治具數(使用率 >= 80%)
    """
    with SessionLocal() as s:
        fixtures = s.query(FixtureDB).all()
        total = len(fixtures)
        active = sum(1 for f in fixtures if f.status == "active")

        # 壽命未達標:有設定 life_value 但未達標的
        under_lifespan = 0
        for f in fixtures:
            if f.life_value:
                ok, _, _ = life_status(f)
                if not ok:
                    under_lifespan += 1

        # 即將更換:使用率 >= 80% 的活躍治具
        need_replacement = 0
        for f in fixtures:
            if f.status == "active" and f.cycle > 0:
                usage_rate = f.used / f.cycle
                if usage_rate >= 0.8:
                    need_replacement += 1

        return {
            "total_fixtures": total,
            "active_fixtures": active,
            "under_lifespan": under_lifespan,
            "need_replacement": need_replacement
        }


@app.get("/stats/undurable")
def stats_undurable():
    """
    返回不耐用治具清單
    - 條件:status='inactive' 且 used > 0 且 used < cycle * 0.6
    - 包含達成率和警示等級
    """
    with SessionLocal() as s:
        fixtures = s.query(FixtureDB).all()
        undurable = []
        for f in fixtures:
            # 不耐用定義:報廢時使用次數未達週期的60%
            if f.status == "inactive" and f.used > 0 and f.used < f.cycle * 0.6:
                achievement = round((f.used / f.cycle) * 100) if f.cycle > 0 else 0
                warning = "danger" if f.used < f.cycle * 0.3 else "warning"
                undurable.append({
                    **row_to_dict(f),
                    "achievement": achievement,
                    "warning": warning
                })
        return undurable


@app.get("/stats/upcoming")
def stats_upcoming():
    """
    返回即將需要更換的治具列表
    - 條件:status='active' 且 used >= cycle * 0.8
    - 按使用率降序排列
    """
    with SessionLocal() as s:
        fixtures = s.query(FixtureDB).all()
        upcoming = []
        for f in fixtures:
            if f.status == "active" and f.cycle > 0:
                usage_rate = f.used / f.cycle
                if usage_rate >= 0.8:
                    upcoming.append({
                        **row_to_dict(f),
                        "usage_rate": round(usage_rate * 100, 1)
                    })
        # 按使用率降序排列
        upcoming.sort(key=lambda x: x["usage_rate"], reverse=True)
        return upcoming


@app.get("/stats/today")
def stats_today():
    """
    返回今日收退料統計
    - receipts: 今日收料列表
    - returns: 今日退料列表
    - total_in: 今日收料總數量
    - total_out: 今日退料總數量
    """
    today_str = date.today().isoformat()
    with SessionLocal() as s:
        receipts = s.query(ReceiptDB).all()
        returns = s.query(ReturnDB).all()

        today_receipts = [row_to_dict(r) for r in receipts if r.dt.startswith(today_str)]
        today_returns = [row_to_dict(r) for r in returns if r.dt.startswith(today_str)]

        total_in = sum(r["qty"] for r in today_receipts)
        total_out = sum(r["qty"] for r in today_returns)

        # 按時間降序排列,取最新3筆
        today_receipts.sort(key=lambda x: x["dt"], reverse=True)
        today_returns.sort(key=lambda x: x["dt"], reverse=True)

        return {
            "receipts": today_receipts[:3],
            "returns": today_returns[:3],
            "total_in": total_in,
            "total_out": total_out
        }