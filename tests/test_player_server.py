"""玩家端大厅服务器：API 行为测试（不依赖外网）。"""

import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request

from player import server as lobby


class LobbyServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        handle, cls.panel_path = tempfile.mkstemp(suffix=".html", text=True)
        with os.fdopen(handle, "w", encoding="utf-8") as fp:
            fp.write("<html><body>PANEL-HTML</body></html>")
        cls.httpd = lobby.create_server(
            port=0, host="127.0.0.1", panel_path=cls.panel_path, host_key="test-key"
        )
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        try:
            os.unlink(cls.panel_path)
        except OSError:
            pass

    def setUp(self):
        lobby.STATE["session"] = None

    # ---------------------------------------------------------------- helpers
    def call(self, path, body=None, host=False):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"}
        if host:
            headers["Cookie"] = "botc_host=test-key"
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            return json.load(exc)

    def create(self, seats=6):
        return self.call(
            "/api/session",
            {
                "script": "测试剧本",
                "seats": [
                    {"seat": i, "role": f"角色{i}", "locked": i <= 2}
                    for i in range(1, seats + 1)
                ],
                "roleInfo": {"角色1": {"t": "镇民", "a": "能力", "icon": "data:image/png;base64,AAA"}},
                "hostName": "说书人",
            },
            host=True,
        )

    # ---------------------------------------------------------------- tests
    def test_empty_lobby(self):
        data = self.call("/api/lobby")
        self.assertFalse(data["active"])

    def test_create_session(self):
        res = self.create(5)
        self.assertTrue(res["ok"])
        self.assertEqual(res["seats"], 5)
        self.assertTrue(res["hostToken"])
        lobby_data = self.call("/api/lobby")
        self.assertTrue(lobby_data["active"])
        self.assertEqual(len(lobby_data["seats"]), 5)
        self.assertFalse(lobby_data["seats"][0]["taken"])

    def test_join_and_duplicate(self):
        self.create()
        first = self.call("/api/join", {"seat": 2, "name": "小王"})
        self.assertTrue(first["ok"])
        self.assertEqual(first["seat"], 2)
        again = self.call("/api/join", {"seat": 2, "name": "小李"})
        self.assertIn("error", again)
        bad = self.call("/api/join", {"seat": 99, "name": "x"})
        self.assertIn("error", bad)

    def test_me_hides_role_before_start(self):
        created = self.create()
        joined = self.call("/api/join", {"seat": 1, "name": "阿明"})
        me = self.call(f"/api/me?token={joined['token']}")
        self.assertTrue(me["active"])
        self.assertEqual(me["seat"], 1)
        self.assertFalse(me["started"])
        self.assertIsNone(me["role"])
        self.assertEqual(me["roleInfo"], {})
        self.assertEqual(me["icon"], "")

        denied = self.call("/api/start", {"hostToken": "wrong"}, host=True)
        self.assertIn("error", denied)

        self.call("/api/start", {"hostToken": created["hostToken"]}, host=True)
        me = self.call(f"/api/me?token={joined['token']}")
        self.assertTrue(me["started"])
        self.assertEqual(me["role"], "角色1")

    def test_start_uses_latest_roles_for_seated_players(self):
        created = self.call("/api/session", {"seats": [
            {"seat": 1, "role": "酒鬼", "cover": "洗衣妇"},
            {"seat": 2, "role": "僧侣"},
        ]}, host=True)
        a = self.call("/api/join", {"seat": 1, "name": "甲"})
        b = self.call("/api/join", {"seat": 2, "name": "乙"})
        setup = {
            "hostToken": created["hostToken"],
            "script": "暗流涌动",
            "seats": [
                {"seat": 1, "role": "镇长", "locked": True},
                {"seat": 2, "role": "酒鬼", "cover": "占卜师"},
            ],
            "roleInfo": {"镇长": {"a": "镇长能力"}, "占卜师": {"a": "占卜师能力"}},
            "board": {"script": "暗流涌动"},
        }
        self.assertTrue(self.call("/api/start", setup, host=True)["ok"])
        self.assertTrue(self.call("/api/draw", {"token": a["token"], "card": 1})["ok"])
        me = self.call(f"/api/me?token={a['token']}")
        self.assertEqual((me["seat"], me["name"], me["role"]), (1, "甲", "镇长"))
        self.assertEqual(me["roleInfo"]["a"], "镇长能力")
        self.assertEqual(me["board"]["script"], "暗流涌动")
        self.assertEqual(self.call("/api/lobby")["script"], "暗流涌动")
        covered = self.call(f"/api/me?token={b['token']}")
        self.assertEqual(covered["role"], "占卜师")
        self.assertEqual(covered["roleInfo"]["a"], "占卜师能力")

        # 重复的开局请求不能改掉已发出的身份或重置抽牌状态。
        setup["seats"][0]["role"] = "僧侣"
        self.call("/api/start", setup, host=True)
        again = self.call(f"/api/me?token={a['token']}")
        self.assertEqual((again["role"], again["card"]), ("镇长", 1))

    def test_invalid_start_does_not_partially_change_seats(self):
        created = self.create(2)
        joined = self.call("/api/join", {"seat": 1, "name": "甲"})
        auth = {"hostToken": created["hostToken"]}
        first = {"seat": 1, "role": "镇长"}
        for seats in ([first], [first, first], [first, {"seat": 2, "role": ""}]):
            with self.subTest(seats=seats):
                res = self.call("/api/start", {**auth, "seats": seats}, host=True)
                self.assertIn("error", res)
                self.assertFalse(self.call("/api/lobby")["started"])
        # 用旧面板的开局请求读取原配置，确认失败的请求没有改写第一个座位。
        self.call("/api/start", auth, host=True)
        self.assertEqual(self.call(f"/api/me?token={joined['token']}")["role"], "角色1")

    def test_newgame_keeps_players(self):
        created = self.create()
        joined = self.call("/api/join", {"seat": 2, "name": "阿明"})
        self.call("/api/start", {"hostToken": created["hostToken"]}, host=True)
        self.call("/api/draw", {"token": joined["token"], "card": 0})
        self.call("/api/reveal", {"token": joined["token"]})

        res = self.call(
            "/api/newgame",
            {"hostToken": created["hostToken"], "seats": [{"seat": 2, "role": "新角色"}]},
            host=True,
        )
        self.assertTrue(res.get("ok"))
        self.assertEqual(res["players"], 1)

        lobby = self.call("/api/lobby")
        self.assertFalse(lobby["started"])
        self.assertEqual(lobby["seats"][1]["player"], "阿明")
        me = self.call(f"/api/me?token={joined['token']}")
        self.assertFalse(me["started"])
        self.assertFalse(me["revealed"])
        self.assertIsNone(me["card"])
        self.assertEqual(me["role"], None)

    def test_newgame_requires_host(self):
        created = self.create()
        denied = self.call("/api/newgame", {"hostToken": created["hostToken"]})
        self.assertIn("error", denied)

    def test_shared_deck_cards(self):
        created = self.create()
        a = self.call("/api/join", {"seat": 1, "name": "甲"})
        b = self.call("/api/join", {"seat": 2, "name": "乙"})
        self.call("/api/start", {"hostToken": created["hostToken"]}, host=True)

        first = self.call("/api/draw", {"token": a["token"], "card": 0})
        self.assertTrue(first.get("ok"))
        # 同一张牌别人不能再拿
        conflict = self.call("/api/draw", {"token": b["token"], "card": 0})
        self.assertIn("error", conflict)
        # 换一张可以
        second = self.call("/api/draw", {"token": b["token"], "card": 1})
        self.assertTrue(second.get("ok"))
        # 自己不能重复抽
        again = self.call("/api/draw", {"token": a["token"], "card": 2})
        self.assertIn("error", again)

        me = self.call(f"/api/me?token={b['token']}")
        self.assertEqual(me["card"], 1)
        self.assertEqual(me["takenCards"], [0, 1])

    def test_drunk_cover_role(self):
        session = self.create()
        # 把 2 号位改成酒鬼 + 伪装镇民
        seats = [{"seat": i + 1, "role": r} for i, r in enumerate(["镇长", "酒鬼", "小恶魔"])]
        seats[1]["cover"] = "占卜师"
        created = self.call("/api/session", {
            "script": "暗流涌动",
            "seats": seats,
            "roleInfo": {
                "镇长": {"t": "镇民", "a": "a1"},
                "酒鬼": {"t": "外来者", "a": "你是酒鬼"},
                "占卜师": {"t": "镇民", "a": "a2"},
                "小恶魔": {"t": "恶魔", "a": "a3"},
            },
            "board": {},
        }, host=True)
        joined = self.call("/api/join", {"seat": 2, "name": "乙"})
        self.call("/api/start", {"hostToken": created["hostToken"]}, host=True)
        me = self.call(f"/api/me?token={joined['token']}")
        self.assertEqual(me["role"], "占卜师")
        self.assertEqual(me["roleInfo"]["a"], "a2")

    def test_host_marks_dead(self):
        created = self.create()
        joined = self.call("/api/join", {"seat": 2, "name": "乙"})
        denied = self.call("/api/dead", {"seat": 2, "dead": True, "hostToken": created["hostToken"]})
        self.assertIn("error", denied)
        self.call("/api/start", {"hostToken": created["hostToken"]}, host=True)
        ok = self.call("/api/dead", {"seat": 2, "dead": True, "hostToken": created["hostToken"]}, host=True)
        self.assertTrue(ok.get("ok"))
        me = self.call(f"/api/me?token={joined['token']}")
        self.assertTrue(me["dead"])
        # 用了死亡票
        vote = self.call("/api/dead", {"seat": 2, "dead": True, "vote": True, "hostToken": created["hostToken"]}, host=True)
        self.assertTrue(vote["deadVote"])
        me = self.call(f"/api/me?token={joined['token']}")
        self.assertTrue(me["deadVote"])

        self.call("/api/dead", {"seat": 2, "dead": False, "vote": False, "hostToken": created["hostToken"]}, host=True)
        me = self.call(f"/api/me?token={joined['token']}")
        self.assertFalse(me["dead"])
        self.assertFalse(me["deadVote"])

    def test_reveal_flow(self):
        created = self.create()
        joined = self.call("/api/join", {"seat": 4, "name": "丙"})
        self.assertIn("error", self.call("/api/reveal", {"token": joined["token"]}))
        self.call("/api/start", {"hostToken": created["hostToken"]}, host=True)
        me = self.call(f"/api/me?token={joined['token']}")
        self.assertTrue(me["started"])
        self.assertFalse(me["revealed"])
        ok = self.call("/api/reveal", {"token": joined["token"]})
        self.assertTrue(ok.get("ok"))
        me = self.call(f"/api/me?token={joined['token']}")
        self.assertTrue(me["revealed"])

    def test_deploy_endpoint_validation(self):
        self.assertIn("error", self.call("/api/deploy", {}))
        if os.name == "nt":
            # 本地面板不允许执行服务器更新
            self.assertIn("error", self.call("/api/deploy", {}, host=True))
        status = self.call("/api/deploy/status", host=True)
        self.assertFalse(status["running"])

    def test_deploy_lock_is_reentrant(self):
        # 更新接口会在持有 _DEPLOY_LOCK 时调用 _deploy_log 写日志；
        # 普通 Lock 会在这里自我死锁，状态接口也会一起卡住。
        self.assertIsInstance(lobby._DEPLOY_LOCK, type(threading.RLock()))

    def test_upload_script_json(self):
        tmp = tempfile.mkdtemp()
        old_upload, old_scripts = self.httpd.upload_dir, self.httpd.scripts_path
        self.httpd.upload_dir = os.path.join(tmp, "uploads")
        self.httpd.scripts_path = os.path.join(tmp, "scripts.jsonl")
        try:
            data = [
                {"id": "_meta", "name": "上传测试", "author": "tester"},
                {"id": "a", "name": "角色甲", "team": "townsfolk", "ability": "甲能力", "firstNight": 10},
                {"id": "b", "name": "角色乙", "team": "townsfolk", "ability": "乙能力"},
                {"id": "c", "name": "角色丙", "team": "townsfolk", "ability": "丙能力"},
                {"id": "d", "name": "角色丁", "team": "outsider", "ability": "丁能力"},
                {"id": "m", "name": "角色爪", "team": "minion", "ability": "爪能力"},
                {"id": "dm", "name": "角色魔", "team": "demon", "ability": "魔能力"},
            ]
            res = self.call("/api/scripts/upload", {"filename": "test.json", "data": data}, host=True)
            self.assertTrue(res.get("ok"), res)
            self.assertEqual(res["entry"]["name"], "上传测试")
            self.assertEqual(len(res["entry"]["roles"]), 6)
            self.assertIn("night", res["entry"])
            self.assertTrue(os.path.exists(os.path.join(self.httpd.upload_dir, "test.json")))
            self.assertTrue(os.path.exists(self.httpd.scripts_path))
            listed = self.call("/api/scripts/uploaded", host=True)
            self.assertTrue(any(item["name"] == "上传测试" for item in listed["scripts"]))
        finally:
            self.httpd.upload_dir, self.httpd.scripts_path = old_upload, old_scripts
            shutil.rmtree(tmp, ignore_errors=True)

    def test_player_board_drops_sentinel_and_uses_base_dist(self):
        seats = [{"seat": i, "role": f"角色{i}"} for i in range(1, 9)]
        created = self.call(
            "/api/session",
            {
                "script": "测试剧本",
                "seats": seats,
                "roleInfo": {},
                "board": {
                    "players": 8,
                    "dist": [4, 2, 1, 1],
                    "legendary": [{"name": "哨兵", "a": "哨兵能力"}, {"name": "官员", "a": "官员能力"}],
                    "teams": {"传奇角色": [{"name": "哨兵"}], "镇民": [{"name": "角色1"}]},
                    "firstNight": ["自定义角色"],
                },
            },
            host=True,
        )
        joined = self.call("/api/join", {"seat": 1, "name": "甲"})
        self.call("/api/start", {"hostToken": created["hostToken"]}, host=True)
        board = self.call(f"/api/me?token={joined['token']}")["board"]
        self.assertEqual(board["dist"], [5, 1, 1, 1], "玩家端配板不能用说书人真实配板/哨兵调整")
        self.assertEqual([row["name"] for row in board["legendary"]], ["官员"], "玩家端不能提示哨兵")
        self.assertEqual(board["teams"]["传奇角色"], [])
        self.assertEqual(board["teams"]["镇民"], [{"name": "角色1"}])
        self.assertEqual(board["firstNight"], ["自定义角色"])

    def test_me_returns_role_icon(self):
        created = self.create()
        joined = self.call("/api/join", {"seat": 1, "name": "甲"})
        self.call("/api/start", {"hostToken": created["hostToken"]}, host=True)
        me = self.call(f"/api/me?token={joined['token']}")
        self.assertTrue(me["icon"].startswith("data:image"))

    def test_reset_clears_players(self):
        created = self.create()
        self.call("/api/join", {"seat": 1, "name": "甲"})
        self.call("/api/reset", {"hostToken": created["hostToken"]}, host=True)
        lobby_data = self.call("/api/lobby")
        self.assertFalse(lobby_data["seats"][0]["taken"])
        self.assertFalse(lobby_data["started"])

    def test_join_url_uses_public_host(self):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/session",
            data=json.dumps({
                "script": "s",
                "seats": [{"seat": 1, "role": "占卜师"}],
                "roleInfo": {},
            }).encode(),
            headers={
                "Content-Type": "application/json",
                "Host": "botc-demo.onrender.com",
                "X-Forwarded-Proto": "https",
                "Cookie": "botc_host=test-key",
            },
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.load(resp)
        self.assertEqual(data["joinUrl"], "https://botc-demo.onrender.com/")

    def test_panel_file_hot_reload(self):
        with open(self.panel_path, "w", encoding="utf-8") as fp:
            fp.write("<html><body>VERSION-ONE</body></html>")
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/host", headers={"Cookie": "botc_host=test-key"}
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            self.assertIn("VERSION-ONE", resp.read().decode("utf-8"))

        with open(self.panel_path, "w", encoding="utf-8") as fp:
            fp.write("<html><body>VERSION-TWO-LONGER</body></html>")
        with urllib.request.urlopen(req, timeout=5) as resp:
            self.assertIn("VERSION-TWO-LONGER", resp.read().decode("utf-8"))

    def test_host_panel_shows_login_without_key(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/host", timeout=5) as resp:
            body = resp.read().decode("utf-8")
        self.assertEqual(resp.status, 200)
        self.assertIn("需要口令", body)
        self.assertNotIn("PANEL-HTML", body)

    def test_login_endpoint(self):
        wrong = self.call("/api/login", {"key": "nope"})
        self.assertIn("error", wrong)
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(
            "POST",
            "/api/login",
            body=json.dumps({"key": "test-key"}),
            headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        self.assertIn("botc_host=test-key", resp.getheader("Set-Cookie") or "")
        conn.close()

    def test_host_key_link_sets_cookie_and_redirects(self):
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/host?key=test-key")
        resp = conn.getresponse()
        self.assertEqual(resp.status, 302)
        self.assertIn("botc_host=test-key", resp.getheader("Set-Cookie") or "")
        self.assertEqual(resp.getheader("Location"), "/host")
        conn.close()

        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/host", headers={"Cookie": "botc_host=test-key"}
        )
        with urllib.request.urlopen(req, timeout=5) as resp2:
            self.assertIn("PANEL-HTML", resp2.read().decode("utf-8"))

    def test_session_requires_host_cookie(self):
        data = self.call("/api/session", {"script": "s", "seats": [{"seat": 1, "role": "占卜师"}]})
        self.assertIn("error", data)

    def test_host_link_requires_cookie(self):
        self.assertIn("error", self.call("/api/host-link"))

    def test_host_link_returns_keyed_url(self):
        data = self.call("/api/host-link", host=True)
        self.assertIn("/host?key=test-key", data["url"])

    def test_key_file_persists_between_starts(self):
        handle, path = tempfile.mkstemp(suffix=".key")
        os.close(handle)
        os.unlink(path)
        first = lobby.create_server(port=0, host="127.0.0.1", key_file=path)
        first.server_close()
        second = lobby.create_server(port=0, host="127.0.0.1", key_file=path)
        try:
            self.assertEqual(first.host_key, second.host_key)
            self.assertTrue(os.path.exists(path))
        finally:
            second.server_close()
            try:
                os.unlink(path)
            except OSError:
                pass

    def test_qr_endpoint_returns_svg(self):
        with urllib.request.urlopen(
            f"http://127.0.0.1:{self.port}/api/qr?text=" + urllib.parse.quote("http://192.168.1.5:8777/"),
            timeout=5,
        ) as resp:
            self.assertIn("svg", resp.headers.get("Content-Type", ""))
            body = resp.read().decode("utf-8")
        self.assertIn("<svg", body)

    def test_qr_rejects_empty(self):
        self.assertIn("error", self.call("/api/qr"))

    def test_player_page_served(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
        self.assertIn("落座", html)
        self.assertIn("/api/join", html)


if __name__ == "__main__":
    unittest.main()
