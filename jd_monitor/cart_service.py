from datetime import datetime, timezone


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class CartService:
    def __init__(self, db):
        self.db = db

    def sync(self, items, source_id=None):
        started = utc_now()
        try:
            with self.db.connect() as conn:
                if source_id:
                    existing = conn.execute(
                        "SELECT id FROM cart_sync_runs WHERE source_id=? AND status='success'", (source_id,)
                    ).fetchone()
                    if existing:
                        return self.report(existing["id"])
                cursor = conn.execute(
                    "INSERT INTO cart_sync_runs(source_id,started_at,status) VALUES (?,?,?)",
                    (source_id, started, "running"),
                )
                run_id = cursor.lastrowid
                seen = []
                for item in items:
                    seen.append(item.sku)
                    conn.execute(
                        """INSERT INTO cart_items
                        (sku,name,url,image_url,quantity,current_price_cents,first_seen_at,last_seen_at,active)
                        VALUES (?,?,?,?,?,?,?,?,1)
                        ON CONFLICT(sku) DO UPDATE SET name=excluded.name,url=excluded.url,
                        image_url=COALESCE(excluded.image_url,cart_items.image_url),quantity=excluded.quantity,
                        current_price_cents=excluded.current_price_cents,last_seen_at=excluded.last_seen_at,active=1""",
                        (item.sku, item.name, item.url, item.image_url, item.quantity,
                         item.price_cents, started, started),
                    )
                    conn.execute(
                        """INSERT INTO cart_price_history(run_id,sku,price_cents,quantity,captured_at)
                        VALUES (?,?,?,?,?)""",
                        (run_id, item.sku, item.price_cents, item.quantity, started),
                    )
                if seen:
                    placeholders = ",".join("?" for _ in seen)
                    conn.execute(f"UPDATE cart_items SET active=0 WHERE sku NOT IN ({placeholders})", seen)
                conn.execute(
                    "UPDATE cart_sync_runs SET finished_at=?,status='success',item_count=? WHERE id=?",
                    (utc_now(), len(items), run_id),
                )
        except Exception as exc:
            # The snapshot transaction is rolled back as one unit. Persist the
            # failure in a fresh transaction so monitoring does not lose it.
            self.record_failure(exc, started_at=started)
            raise
        return self.report(run_id)

    def record_failure(self, error, started_at=None):
        now = utc_now()
        with self.db.connect() as conn:
            cursor = conn.execute(
                """INSERT INTO cart_sync_runs(started_at,finished_at,status,error)
                VALUES (?,?,'failed',?)""", (started_at or now, now, str(error)),
            )
            return cursor.lastrowid

    def latest_run_id(self):
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT id FROM cart_sync_runs WHERE status='success' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return row[0] if row else None

    def report(self, run_id=None):
        run_id = run_id or self.latest_run_id()
        if not run_id:
            return {"run_id": None, "captured_at": None, "items": [], "summary": {"total": 0}}
        with self.db.connect() as conn:
            run = conn.execute("SELECT * FROM cart_sync_runs WHERE id=?", (run_id,)).fetchone()
            rows = conn.execute(
                """SELECT h.sku,i.name,i.url,i.image_url,h.price_cents,h.quantity,
                (SELECT h2.price_cents FROM cart_price_history h2
                 WHERE h2.sku=h.sku AND h2.run_id<h.run_id ORDER BY h2.run_id DESC LIMIT 1) previous_price_cents,
                (SELECT MIN(h3.price_cents) FROM cart_price_history h3 WHERE h3.sku=h.sku) historical_low_cents,
                (SELECT MAX(h4.price_cents) FROM cart_price_history h4 WHERE h4.sku=h.sku) historical_high_cents,
                (SELECT COUNT(*) FROM cart_price_history h5 WHERE h5.sku=h.sku) sample_count
                ,(SELECT h6.price_cents FROM cart_price_history h6
                  WHERE h6.sku=h.sku AND julianday(h6.captured_at) <= julianday(h.captured_at)-7
                  ORDER BY julianday(h6.captured_at) DESC LIMIT 1) week_ago_price_cents
                ,(SELECT h7.captured_at FROM cart_price_history h7
                  WHERE h7.sku=h.sku AND julianday(h7.captured_at) <= julianday(h.captured_at)-7
                  ORDER BY julianday(h7.captured_at) DESC LIMIT 1) week_reference_at
                FROM cart_price_history h JOIN cart_items i ON i.sku=h.sku
                WHERE h.run_id=? ORDER BY h.price_cents DESC""", (run_id,),
            ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            previous = item["previous_price_cents"]
            item["change_cents"] = item["price_cents"] - previous if previous is not None else None
            item["change_percent"] = round(item["change_cents"] / previous * 100, 2) if previous else None
            week_ago = item["week_ago_price_cents"]
            item["week_change_cents"] = item["price_cents"] - week_ago if week_ago is not None else None
            item["week_change_percent"] = round(item["week_change_cents"] / week_ago * 100, 2) if week_ago else None
            historical_low = item["historical_low_cents"]
            item["above_historical_low_percent"] = (
                round((item["price_cents"] - historical_low) / historical_low * 100, 2)
                if historical_low else None
            )
            item["at_historical_low"] = item["price_cents"] == historical_low
            items.append(item)
        drops = [i for i in items if (i["change_cents"] or 0) < 0]
        rises = [i for i in items if (i["change_cents"] or 0) > 0]
        unchanged = [i for i in items if i["change_cents"] == 0]
        return {
            "run_id": run_id,
            "captured_at": run["finished_at"],
            "items": items,
            "summary": {
                "total": len(items), "drops": len(drops), "rises": len(rises),
                "unchanged": len(unchanged),
                "new": sum(1 for i in items if i["previous_price_cents"] is None),
                "cart_total_cents": sum(i["price_cents"] * i["quantity"] for i in items),
                "total_change_cents": sum((i["change_cents"] or 0) * i["quantity"] for i in items),
            },
        }

    def compact_changes(self, run_id=None):
        report = self.report(run_id)
        return {
            "captured_at": report["captured_at"],
            "summary": report["summary"],
            "changed_items": [
                {k: item[k] for k in ("sku", "name", "price_cents", "previous_price_cents",
                                       "change_cents", "change_percent", "historical_low_cents", "sample_count")}
                for item in report["items"] if item["change_cents"] not in (None, 0)
            ],
        }

    def compact_price_table(self, run_id=None):
        report = self.report(run_id)
        return {
            "run_id": report["run_id"],
            "captured_at": report["captured_at"],
            "summary": report["summary"],
            "items": [
                {
                    "sku": item["sku"],
                    "name": item["name"] if len(item["name"]) <= 60 else item["name"][:59] + "…",
                    "current_price_cents": item["price_cents"],
                    "historical_low_cents": item["historical_low_cents"],
                    "week_ago_price_cents": item["week_ago_price_cents"],
                    "week_change_percent": item["week_change_percent"],
                    "above_historical_low_percent": item["above_historical_low_percent"],
                    "at_historical_low": item["at_historical_low"],
                    "sample_count": item["sample_count"],
                }
                for item in report["items"]
            ],
        }

    def dashboard(self):
        report = self.report()
        with self.db.connect() as conn:
            run = conn.execute(
                "SELECT * FROM cart_sync_runs ORDER BY id DESC LIMIT 1"
            ).fetchone()
            analysis = conn.execute(
                "SELECT content,model,created_at FROM daily_analyses ORDER BY id DESC LIMIT 1"
            ).fetchone()
        report["last_run"] = dict(run) if run else None
        report["analysis"] = dict(analysis) if analysis else None
        return report

    def save_analysis(self, run_id, model, input_items, content):
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO daily_analyses(run_id,model,input_items,content) VALUES (?,?,?,?)",
                (run_id, model, input_items, content),
            )
