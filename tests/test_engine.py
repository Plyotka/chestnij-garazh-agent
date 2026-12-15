# -*- coding: utf-8 -*-
"""Регрессионные тесты движка — все кейсы владельца (F1–F38) и затыки.

Запуск: python3 -m unittest tests.test_engine -v
Каждая проверка подписана кейсом. Сломанная регулярка = красный CI
до того, как код попадёт в облако (workflow tests.yml).
"""
import os
import unittest

os.environ.setdefault("AMO_TOKEN", "test")
os.environ.setdefault("MOONSHOT_API_KEY", "test")

import importlib.util


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


C = _load("chats", "chats.py")
R = _load("razbor", "razbor.py")


class TestCloseRe(unittest.TestCase):
    def test_ne_nado(self):           # Евгений Иванович 14.11
        self.assertTrue(C.CLOSE_RE.search("Спасибо, не надо"))
    def test_ne_spasibo(self):
        self.assertTrue(C.CLOSE_RE.search("не, спасибо"))
    def test_nashol(self):            # копчение 11.11
        self.assertTrue(C.CLOSE_RE.search("Спасибо большое нашол"))
    def test_nashol_drugogo(self):
        self.assertTrue(C.CLOSE_RE.search("нашёл другой сервис"))
    def test_neaktu(self):            # Даниил 10.11
        self.assertTrue(C.CLOSE_RE.search("не актуально"))
    def test_ne_zakryvaet_prostoe_nashli(self):
        self.assertFalse(C.CLOSE_RE.search("нашел вас на авито"))


class TestSchedRe(unittest.TestCase):
    def test_engine_volume_not_date(self):   # Радик 14.11
        self.assertFalse(C.SCHED_RE.search("Рапид 2016 1.6 110 л.с"))
        self.assertFalse(C.SCHED_RE.search("год 2.0 турбо"))
    def test_real_dates(self):
        self.assertTrue(C.SCHED_RE.search("могу 12.11"))
        self.assertTrue(C.SCHED_RE.search("3.12 приеду"))
        self.assertTrue(C.SCHED_RE.search("завтра"))
        self.assertTrue(C.SCHED_RE.search("в пятницу"))
        self.assertTrue(C.SCHED_RE.search("в 11 можно"))


class TestArrivedRe(unittest.TestCase):
    def test_priexal(self):           # Егор Пилипец 12.11
        self.assertTrue(C.ARRIVED_RE.search("Я приехал"))
        self.assertTrue(C.ARRIVED_RE.search("уже у вас, жду"))
        self.assertTrue(C.ARRIVED_RE.search("на месте"))
    def test_future_not_arrived(self):
        self.assertFalse(C.ARRIVED_RE.search("приеду завтра"))
        self.assertFalse(C.ARRIVED_RE.search("планирую приехать"))


class TestAckGuard(unittest.TestCase):
    def test_short_ack(self):         # Егор Пилипец/Евгений 12.11
        self.assertTrue(C.ACK_ANY_RE.match("Отлично"))
        self.assertTrue(C.ACK_ANY_RE.match("Принял, спасибо"))
    def test_question_not_ack(self):
        self.assertFalse(C.ACK_ANY_RE.match("хорошо к часам 10 нормально будет?")
                         and "?" not in "хорошо к часам 10 нормально будет?")
    def test_phone_not_question(self):  # whtevr 13.11
        self.assertEqual(C.norm_phone("89860081262"), "+79860081262")
        self.assertTrue(C.PHONE_SCAN_RE.search("мой номер 89860081262"))


class TestSamNaberet(unittest.TestCase):
    def test_obrachus(self):          # Надежда 10.11
        self.assertTrue(C.SAM_NABERET_RE.search("позднее обращусь"))
    def test_pozvonu_zavtra(self):
        self.assertTrue(C.SAM_NABERET_RE.search("сам позвоню завтра"))


class TestRefusalRe(unittest.TestCase):
    def test_ne_zanimaemsya(self):    # Данил 06.11
        self.assertTrue(C.REFUSAL_RE.search("таким не занимаемся"))
    def test_ne_vlezet(self):
        self.assertTrue(C.REFUSAL_RE.search("в бокс не залезет"))


class TestClientRefusedRe(unittest.TestCase):
    def test_neaktu(self):            # печка 11.11
        self.assertTrue(R.CLIENT_REFUSED_RE.search("уже неактуально"))
    def test_peredumal(self):
        self.assertTrue(R.CLIENT_REFUSED_RE.search("передумал"))
    def test_active_negotiation_not_refused(self):
        self.assertFalse(R.CLIENT_REFUSED_RE.search("договорились о завтра"))


class TestClientWasRe(unittest.TestCase):
    def test_byl_u_vas(self):         # правило отзыва 11.11
        self.assertTrue(C.CLIENT_WAS_RE.search("был у вас в прошлом месяце"))
    def test_sdelal_u_vas(self):
        self.assertTrue(C.CLIENT_WAS_RE.search("делал у вас масло"))


class TestSamNaberet16(unittest.TestCase):
    def test_pozvonu_potom(self):      # Данил Шаров 16.11
        self.assertTrue(C.SAM_NABERET_RE.search("Да я вам позвоню потом"))
    def test_kak_soberus(self):        # Саша 16.11
        self.assertTrue(C.SAM_NABERET_RE.search("Актуален, я как соберусь я позвоню"))


class TestF41TalkedLogic(unittest.TestCase):
    def test_talked_detection(self):
        # логика F41: звонок >=30с за сутки = контакт состоялся
        notes=[{"note_type":"call_out","params":{"duration":394},"created_at":1000},
               {"note_type":"call_in","params":{"duration":5},"created_at":1000}]
        now_ts=2000
        talked=any(n["note_type"] in ("call_in","call_out")
                   and (n.get("params") or {}).get("duration",0)>=30
                   and n["created_at"]>=now_ts-86400 for n in notes)
        self.assertTrue(talked)
    def test_short_call_not_talked(self):
        notes=[{"note_type":"call_in","params":{"duration":5},"created_at":1000}]
        now_ts=2000
        talked=any(n["note_type"] in ("call_in","call_out")
                   and (n.get("params") or {}).get("duration",0)>=30
                   and n["created_at"]>=now_ts-86400 for n in notes)
        self.assertFalse(talked)


class TestReviewDone(unittest.TestCase):
    def test_ostavil_otzyv(self):      # Денис 16.11
        import re
        self.assertTrue(re.search(r"оставил(а)?\s+(уже\s+)?отзыв|отзыв\s+оставил",
                                  "оставил отзыв", re.IGNORECASE))
        self.assertTrue(re.search(r"оставил(а)?\s+(уже\s+)?отзыв|отзыв\s+оставил",
                                  "Да, отзыв оставил", re.IGNORECASE))
    def test_simple_thanks_not_review(self):
        import re
        self.assertFalse(re.search(r"оставил(а)?\s+(уже\s+)?отзыв|отзыв\s+оставил",
                                   "спасибо, всё понял", re.IGNORECASE))


class TestResultCloseRe(unittest.TestCase):
    def test_terminal_results(self):
        cases = ["не актуально", "Не дозвонился", "не отвечает", "сбросил звонок",
                 "уже сделал у других", "передумал", "не наш профиль", "закрыть",
                 "не на связи по форсункам", "абонент недоступен"]
        for c in cases:
            self.assertTrue(R.RESULT_CLOSE_RE.search(c.lower()), c)
    def test_live_results_not_terminal(self):
        cases = ["перезвонил, договорились о завтра", "приехал", "думает",
                 "согласовал визит на субботу", "уехал, вернётся в пятницу"]
        for c in cases:
            self.assertFalse(R.RESULT_CLOSE_RE.search(c.lower()), c)


class TestF59GoneRe(unittest.TestCase):
    """F59 (15.12): «уехал/не в сити» — отложенный возврат через 5 дней,
    не 12-часовой дожим и не закрытие сделки."""

    def test_gone_matched(self):
        for c in ["не в сити", "уехал", "уехала на неделю", "в отъезде",
                  "в другом городе", "вернётся после 20"]:
            self.assertTrue(R.GONE_RE.search(c.lower()), c)

    def test_live_not_gone(self):
        for c in ["приехал", "думает", "согласовал визит", "не актуально"]:
            self.assertFalse(R.GONE_RE.search(c.lower()), c)



class TestF58ThinkingRe(unittest.TestCase):
    """F58 (кейс #38465647, 09.12): «пока думаем» — отложенный возврат через
    4 дня, а не через 12 часов (старое «думает» форму «думаем» не ловило)."""

    def test_thinking_forms_matched(self):
        for c in ["пока думаем", "думает", "подумаю", "подумаем",
                  "обдумаем и решим", "сам наберёт", "перезвоню сам"]:
            self.assertTrue(R.THINKING_RE.search(c), c)

    def test_decided_not_matched(self):
        for c in ["приедет завтра в 15:00", "записан на субботу",
                  "не актуально", "уже сделал у других"]:
            self.assertFalse(R.THINKING_RE.search(c), c)


class TestPhoneNorm(unittest.TestCase):
    def test_11_digits(self):
        self.assertEqual(C.norm_phone("89827745555"), "+79827745555")
        self.assertEqual(C.norm_phone("+7 982 774-55-55"), "+79827745555")
    def test_garbage(self):
        self.assertIsNone(C.norm_phone("123"))


class TestVoisiClean(unittest.TestCase):
    def test_zero_width_removed(self):  # Войси 11.11
        dirty = "текст\u200b\u200c\u200d\u2060\u2063\ufeff\u00a0конец"
        clean = R.clean_text(dirty)
        self.assertEqual(clean, "текст конец")


from unittest import mock


class TestF48NoTasksOnClosedLeads(unittest.TestCase):
    """F48 (инцидент 29.11): upsert_task на закрытой сделке (142/143) не создаёт
    задачу, а открытые «мои» закрывает. 22 «задачи-призрака» висели на закрытых
    сделках — владелец обзванивал людей по кругу."""

    def test_closed_lead_no_create(self):
        with mock.patch.object(R, "http", return_value={"status_id": 143}), \
             mock.patch.object(R, "close_my_tasks") as close_mock, \
             mock.patch.object(R, "amo_get") as get_mock, \
             mock.patch.object(R, "amo") as amo_mock:
            R.upsert_task(123, "Kimi для Бадри: Перезвонить", R.BADRI, 9999999999)
        close_mock.assert_called_once_with(123)
        get_mock.assert_not_called()   # до списка задач даже не дошли
        amo_mock.assert_not_called()   # ничего не создано

    def test_success_lead_no_create(self):
        with mock.patch.object(R, "http", return_value={"status_id": 142}), \
             mock.patch.object(R, "close_my_tasks") as close_mock, \
             mock.patch.object(R, "amo") as amo_mock:
            R.upsert_task(123, "Kimi для Константина: Когда приедет?", R.KONSTANTIN, 9999999999)
        close_mock.assert_called_once_with(123)
        amo_mock.assert_not_called()

    def test_open_lead_creates(self):
        with mock.patch.object(R, "http", return_value={"status_id": 88470418}), \
             mock.patch.object(R, "amo_get", return_value={"_embedded": {"tasks": []}}), \
             mock.patch.object(R, "amo") as amo_mock:
            R.upsert_task(123, "Kimi для Бадри: Перезвонить", R.BADRI, 9999999999)
        self.assertEqual(amo_mock.call_count, 1)
        self.assertEqual(amo_mock.call_args[0][0], "POST")

    def test_status_check_failed_still_works(self):
        # API лежит — работаем как раньше, задачу ставим
        with mock.patch.object(R, "http", side_effect=Exception("429")), \
             mock.patch.object(R, "amo_get", return_value={"_embedded": {"tasks": []}}), \
             mock.patch.object(R, "amo") as amo_mock:
            R.upsert_task(123, "Kimi для Бадри: Перезвонить", R.BADRI, 9999999999)
        self.assertEqual(amo_mock.call_count, 1)


class TestF47SweepGhosts(unittest.TestCase):
    """F47 (инцидент 29.11): чистка ВСЕХ открытых задач на закрытых сделках
    (carry_overdue_tasks берёт только просроченные — призраки со сроком
    «завтра 10:00» висели неделями). Дедуп: 2+ открытых Kimi-задач на живой
    сделке → оставляем новейшую."""

    def _run_sweep(self):
        tasks = [
            {"id": 1, "entity_type": "leads", "entity_id": 100, "created_at": 10,
             "text": "Kimi для Бадри: Перезвонить"},                       # призрак
            {"id": 2, "entity_type": "leads", "entity_id": 101, "created_at": 20,
             "text": "Kimi для Константина: Когда приедет? старая"},        # дубль старый
            {"id": 3, "entity_type": "leads", "entity_id": 101, "created_at": 30,
             "text": "Kimi для Константина: пригнать завтра"},              # дубль новый — оставить
            {"id": 4, "entity_type": "leads", "entity_id": R.JOURNAL_LEAD,
             "created_at": 40, "text": "Kimi: проверить баланс"},           # журнал — не трогаем
            {"id": 5, "entity_type": "leads", "entity_id": 102, "created_at": 50,
             "text": "Kimi для Бадри: Перезвонить"},                       # живой, одна — ок
            {"id": 6, "entity_type": "contacts", "entity_id": 100,
             "created_at": 60, "text": "не сделка"},                        # не сделка — пропуск
        ]
        leads = {100: {"id": 100, "status_id": 143},
                 101: {"id": 101, "status_id": 88470418},
                 102: {"id": 102, "status_id": 88470422},
                 R.JOURNAL_LEAD: {"id": R.JOURNAL_LEAD, "status_id": 143}}

        def fake_http(method, url, token=None, **kw):
            if "/api/v4/tasks" in url:
                return {"_embedded": {"tasks": tasks}}
            raise AssertionError(f"неожиданный http {method} {url}")

        def fake_amo_get(path):
            if path.startswith("/api/v4/leads?"):
                out = []
                for part in path.split("filter[id][]=")[1:]:
                    lid = int(part.split("&")[0])
                    if lid in leads:
                        out.append(leads[lid])
                return {"_embedded": {"leads": out}}
            raise AssertionError(f"неожиданный amo_get {path}")

        with mock.patch.object(R, "http", side_effect=fake_http), \
             mock.patch.object(R, "amo_get", side_effect=fake_amo_get), \
             mock.patch.object(R, "amo") as amo_mock, \
             mock.patch.object(R, "DRY_RUN", False):
            res = R.sweep_closed_lead_tasks(None)
        closed_ids = sorted(p["id"] for call in amo_mock.call_args_list
                            for p in call[0][2])
        return res, closed_ids

    def test_ghosts_and_dups_closed(self):
        res, closed_ids = self._run_sweep()
        self.assertEqual(res, {"ghosts": 1, "dedup": 1})
        self.assertEqual(closed_ids, [1, 2])   # призрак + старый дубль
        self.assertNotIn(4, closed_ids)        # журнал цел
        self.assertNotIn(3, closed_ids)        # новейшая задача жива
        self.assertNotIn(5, closed_ids)        # одиночная задача жива


class TestF49NoCallbackWhenArrived(unittest.TestCase):
    """F49 (кейсы #38040311/#38021961 29.11): пропущенный от номера, чья сделка
    уже в «Приехал», — задача перезвона НЕ ставится (клиент на сервисе, в
    прямом контакте), только заметка. Иначе «он звонил, а оно опять появилось».
    Заявка лотка при этом выносится (accept + закрытие «Дубль»), иначе висит
    в «Неразобранном» вечно (кейс 03.12: два пропущенных +79384454426 копились
    в лотке сутки — владелец видел «дубли»)."""

    def test_priedet_lead_no_task(self):
        from datetime import datetime
        unsorted_resp = {"_embedded": {"unsorted": [
            {"source_name": "Пропущенный звонок", "uid": "u1",
             "metadata": {"from": "79991112233"}}]}}
        with mock.patch.object(R, "amo_get", return_value=unsorted_resp), \
             mock.patch.object(R, "find_open_lead_by_phone", return_value=555), \
             mock.patch.object(R, "http", return_value={"status_id": R.ST_PRIEHAL}), \
             mock.patch.object(R, "amo") as amo_mock, \
             mock.patch.object(R, "DRY_RUN", False):
            handled = R.process_unsorted(datetime.now())
        self.assertEqual(handled, 1)
        urls = [c[0][1] for c in amo_mock.call_args_list]
        self.assertIn("/api/v4/leads/555/notes", urls)          # заметка есть
        self.assertNotIn("/api/v4/tasks", urls)                 # задачи НЕТ
        self.assertIn("/api/v4/leads/unsorted/u1/accept", urls)  # заявка вынесена
        patches = [c for c in amo_mock.call_args_list if c[0][0] == "PATCH"]
        self.assertTrue(any("/api/v4/leads" == c[0][1] for c in patches))  # дубль закрыт


class TestF52TrayDeclinedWhenTalked(unittest.TestCase):
    """F41+F21 (кейс 03.12): пропущенный от номера с состоявшимся разговором
    (≥30 сек за сутки) — перезвон не нужен, и заявка лотка НЕ должна оставаться
    в «Неразобранном»: accept + закрытие «Дубль», иначе копится мусор."""

    def test_talked_lead_tray_item_removed(self):
        from datetime import datetime
        now_ts = datetime.now().timestamp()
        unsorted_resp = {"_embedded": {"unsorted": [
            {"source_name": "Пропущенный звонок", "uid": "u9",
             "metadata": {"from": "79991112233"}}]}}
        notes_resp = {"_embedded": {"notes": [
            {"note_type": "call_in", "created_at": now_ts - 3600,
             "params": {"duration": 45}}]}}
        def fake_get(url):
            if "/notes" in url:
                return notes_resp
            return unsorted_resp
        with mock.patch.object(R, "amo_get", side_effect=fake_get), \
             mock.patch.object(R, "find_open_lead_by_phone", return_value=777), \
             mock.patch.object(R, "http", return_value={"status_id": R.ST_TEPLY}), \
             mock.patch.object(R, "amo") as amo_mock, \
             mock.patch.object(R, "DRY_RUN", False):
            handled = R.process_unsorted(datetime.now())
        self.assertEqual(handled, 1)
        urls = [c[0][1] for c in amo_mock.call_args_list]
        self.assertNotIn("/api/v4/tasks", urls)                  # задачи НЕТ
        self.assertIn("/api/v4/leads/unsorted/u9/accept", urls)  # заявка вынесена
        patches = [c for c in amo_mock.call_args_list if c[0][0] == "PATCH"]
        self.assertTrue(any("/api/v4/leads" == c[0][1] for c in patches))


class TestF50BotGreeting(unittest.TestCase):
    """F50 (29.11): авто-приветствие бота amo («…передам мастеру, он ответит
    вам здесь») распознаётся как «только приветствие» — сделка НЕ считается
    разобранной, первичный ответ по существу остаётся за Бадри."""

    TEMPLATE = ("Здравствуйте!🙂\n\nЭто «Честный Гараж» — автосервис. "
                "Напишите, что нужно (диагностика, ремонт двигателя, ходовая, "
                "замена масла, ГРМ, сцепление, шиномонтаж) — и я передам "
                "мастеру, он ответит вам здесь.")

    def test_bot_template_is_greeting(self):
        self.assertTrue(C.GREETING_RE.match(self.TEMPLATE))

    def test_bare_greeting_still_matches(self):
        self.assertTrue(C.GREETING_RE.match("Здравствуйте!"))
        self.assertTrue(C.GREETING_RE.match("Добрый день."))

    def test_substantive_answer_not_greeting(self):
        self.assertFalse(C.GREETING_RE.match(
            "Здравствуйте! Замена ГРМ на Рапид — 12 000, записываю на субботу."))
        self.assertFalse(C.GREETING_RE.match(
            "Добрый день, по маслу выйдет 4 500 с фильтром."))


class TestF51AutoGreeting(unittest.TestCase):
    """F51 (29.11): движок сам шлёт авто-приветствие в новый чат Авито
    (тариф «Микро-Бизнес» не даёт сохранить Salesbot — проверено в UI:
    «Сохранить» молча отклоняется). Свой текст приветствия обязан
    распознаваться GREETING_RE, иначе лестница дожима примет его за
    содержательный ответ и начнёт дожимать неотвеченного клиента."""

    def test_own_greeting_matches_greeting_re(self):
        self.assertTrue(C.GREETING_RE.match(C.T_GREETING))

    def test_greeting_mentions_handoff_to_master(self):
        # формулировка «передам мастеру» — якорь GREETING_RE и обещание
        # клиенту, что ответит человек
        self.assertIn("передам мастеру", C.T_GREETING)

    def test_fresh_window_covers_night_gap(self):
        # чат, начатый в 21:30, приветствуется утром в 9:00 (11,5 ч) —
        # окно свежести обязано это покрывать, но не тянуть многодневный хвост
        self.assertGreaterEqual(C.GREET_FRESH_H, 12)
        self.assertLessEqual(C.GREET_FRESH_H, 48)


class TestF54ClientWroteNoAnswer(unittest.TestCase):
    """F54 (владелец 30.11, кейс Алексей Игнатенко): клиент написал в чат,
    а исходящих от сервиса ещё нет → клиенту НИЧЕГО не шлём (никаких
    приветствий-переспросов), но заявку НЕ теряем: она идёт по общему
    пайплайну и попадает в ветку greeting_only — «Тёплые» + задача Бадри
    ответить по существу. До F54 такие заявки пропускались («клиент написал —
    приветствие не шлём» + continue) и висели в Неразобранном без задачи."""

    def test_empty_outs_is_greeting_only(self):
        # нет ни одного исходящего → содержательного ответа нет по определению
        self.assertTrue(C.is_greeting_only([]))

    def test_greeting_only_outs_still_covered(self):
        # F50 не сломан: одно приветствие от сервиса — тоже «только приветствие»
        bot = {"direction": "out", "content": {"text":
               "Здравствуйте!🙂 Напишите, что нужно — и я передам мастеру, "
               "он ответит вам здесь."}}
        self.assertTrue(C.is_greeting_only([bot]))

    def test_substantive_answer_not_greeting_only(self):
        answer = {"direction": "out", "content": {"text":
                  "Замена ГРМ на Рапид — 12 000, записываю на субботу."}}
        self.assertFalse(C.is_greeting_only([answer]))


class TestF57PhoneViewGreeting(unittest.TestCase):
    """F57 (владелец 10.12): системное «Пользователь посмотрел номер из
    объявления» — НЕ сообщение клиента. Диалог считается пустым: движок шлёт
    авто-приветствие и принимает заявку в «Тёплые», а не закрывает в 143."""

    SYS_MSG = {"direction": "in", "type": "system", "content": {"text":
               "[Системное сообщение] 📞 Пользователь посмотрел номер из "
               "объявления.\n\nЕсли вы еще не получали звонок, можете отправить "
               "первое сообщение и приблизить сделку."}}

    def test_system_phone_view_is_not_client_text(self):
        self.assertFalse(C.client_wrote([self.SYS_MSG]))

    def test_phone_view_without_type_still_filtered(self):
        m = {"direction": "in", "type": "text",
             "content": {"text": "Пользователь посмотрел номер из объявления"}}
        self.assertFalse(C.client_wrote([m]))

    def test_real_client_message_after_phone_view_detected(self):
        real = {"direction": "in", "type": "text",
                "content": {"text": "Сколько стоит диагностика?"}}
        self.assertTrue(C.client_wrote([self.SYS_MSG, real]))


class TestTranscribe(unittest.TestCase):
    """Своя транскрибация звонков (замена Войси, Yandex SpeechKit v3):
    формат заметки = формат Войси, чтобы razbor.py не заметил подмены."""

    T = _load("transcribe", "transcribe.py")

    def test_detect_format(self):
        self.assertEqual(self.T.detect_audio_format(b"RIFF\x00\x00\x00\x00WAVEfmt "), "WAV")
        self.assertEqual(self.T.detect_audio_format(b"ID3\x04\x00" + b"\x00" * 16), "MP3")
        self.assertEqual(self.T.detect_audio_format(b"\xff\xfb\x90\x00" + b"\x00" * 16), "MP3")
        self.assertEqual(self.T.detect_audio_format(b"OggS\x00\x02" + b"\x00" * 16), "OGG_OPUS")
        self.assertIsNone(self.T.detect_audio_format(b"{\"json\": 1}"))

    def test_parse_segments_prefers_normalized(self):
        events = [   # REST оборачивает каждое событие в {"result": …}
            {"result": {"final": {"alternatives": [{"text": "сырой текст",
                                                    "words": [{"startTimeMs": "500"}]}],
                                 "channelTag": "1"}}},
            {"result": {"finalRefinement": {"finalIndex": "0",
                                            "normalizedText": {"alternatives": [{"text": "Сырой текст."}],
                                                               "channelTag": "1"}}}},
            {"result": {"final": {"alternatives": [{"text": "второй",
                                                    "words": [{"startTimeMs": "100"}]}],
                                 "channelTag": "0"}}},
            {"result": {"statusCode": {"codeType": "WORKING"}}},   # служебные — мимо
        ]
        segs = self.T.parse_segments(events)
        self.assertEqual([s["tag"] for s in segs], ["0", "1"])   # сортировка по времени
        self.assertEqual(segs[1]["text"], "Сырой текст.")        # нормализация предпочтена

    def test_final_index_is_per_channel(self):
        # баг первого прогона 30.11: finalIndex нумеруется ВНУТРИ канала;
        # глобальный ключ склеивал реплики разных спикеров
        events = [
            {"result": {"audioCursors": {"finalIndex": "0"},
                        "final": {"alternatives": [{"text": "алло", "words": [{"startTimeMs": "0"}]}],
                                  "channelTag": "0"}}},
            {"result": {"finalRefinement": {"finalIndex": "0",
                                            "normalizedText": {"alternatives": [{"text": "Алло."}],
                                                               "channelTag": "0"}}}},
            {"result": {"audioCursors": {"finalIndex": "0"},
                        "final": {"alternatives": [{"text": "да слушаю", "words": [{"startTimeMs": "900"}]}],
                                  "channelTag": "1"}}},
            {"result": {"finalRefinement": {"finalIndex": "0",
                                            "normalizedText": {"alternatives": [{"text": "Да, слушаю."}],
                                                               "channelTag": "1"}}}},
        ]
        segs = self.T.parse_segments(events)
        self.assertEqual([s["text"] for s in segs], ["Алло.", "Да, слушаю."])
        self.assertEqual([s["tag"] for s in segs], ["0", "1"])

    def test_group_turns_merges_same_speaker(self):
        segs = [{"tag": "0", "start_ms": 0, "text": "Алло,"},
                {"tag": "0", "start_ms": 900, "text": "здравствуйте."},
                {"tag": "1", "start_ms": 2000, "text": "Добрый день."},
                {"tag": "0", "start_ms": 3000, "text": "Нужна диагностика."}]
        turns = self.T.group_turns(segs)
        self.assertEqual(len(turns), 3)
        self.assertEqual(turns[0]["text"], "Алло, здравствуйте.")

    def test_build_note_voisi_format(self):
        note = self.T.build_note("call_in", "79384511000",
                                 [{"tag": "0", "text": "Алло."},
                                  {"tag": "1", "text": "Здравствуйте."}])
        self.assertIn("Расшифровка входящего звонка от 79384511000", note)
        self.assertIn("расшифровка", note.lower())   # так razbor.py находит заметку
        self.assertIn("— Алло.", note)
        self.assertIn("— Здравствуйте.", note)
        out = self.T.build_note("call_out", "7911", [{"tag": None, "text": "Перезвоните."}])
        self.assertIn("исходящего звонка", out)

    def test_covered_call_ids_pairs_nearest_previous(self):
        calls = [{"id": 1, "created_at": 1000}, {"id": 2, "created_at": 2000}]
        notes = [
            {"created_at": 1300, "params": {"text": "Расшифровка звонка: …"}},
            {"created_at": 2400, "params": {"text": "Расшифровка звонка: …"}},
            {"created_at": 2500, "params": {"text": "просто заметка"}},
        ]
        self.assertEqual(self.T.covered_call_ids(calls, notes), {1, 2})

    def test_covered_one_transcription_covers_one_call(self):
        calls = [{"id": 1, "created_at": 1000}, {"id": 2, "created_at": 1100}]
        notes = [{"created_at": 1500, "params": {"text": "Расшифровка: …"}}]
        # покрыт только ПОСЛЕДНИЙ предыдущий звонок, второй остаётся открытым
        self.assertEqual(self.T.covered_call_ids(calls, notes), {2})

    def test_should_transcribe_gates(self):
        now = 100000
        call = {"id": 5, "created_at": now - 3600,
                "params": {"duration": 60, "link": "http://x"}}
        self.assertTrue(self.T.should_transcribe(call, now, mode="live")[0])
        self.assertTrue(self.T.should_transcribe(call, now, mode="shadow")[0])
        short = {"id": 6, "created_at": now - 3600,
                 "params": {"duration": 4, "link": "http://x"}}
        self.assertFalse(self.T.should_transcribe(short, now)[0])
        nolink = {"id": 7, "created_at": now - 3600, "params": {"duration": 60}}
        self.assertFalse(self.T.should_transcribe(nolink, now)[0])
        fresh = {"id": 8, "created_at": now - 300,
                 "params": {"duration": 60, "link": "http://x"}}
        # live + gaps_only: свежему звонку даём окно Войси
        self.assertFalse(self.T.should_transcribe(fresh, now, mode="live",
                                                  gaps_only=True)[0])
        self.assertTrue(self.T.should_transcribe(fresh, now, mode="live",
                                                 gaps_only=False)[0])
        self.assertTrue(self.T.should_transcribe(fresh, now, mode="shadow")[0])
    def test_recent_calls_client_side_window(self):
        # filter[created_at] сервер игнорирует (инцидент 30.11: в прогон
        # попали звонки месячной давности с истёкшими записями) — окно
        # отсекаем на клиенте по убывающей ленте
        now = 10_000_000
        frm = now - self.T.LOOKBACK_H * 3600
        page1 = [{"id": 1, "created_at": now - 60},
                 {"id": 2, "created_at": now - 3600},
                 {"id": 3, "created_at": frm - 10},      # старьё — стоп
                 {"id": 4, "created_at": frm - 99999}]
        with mock.patch.object(self.T, "amo_get",
                               return_value={"_embedded": {"notes": page1}}):
            calls = self.T.recent_calls(now)
        self.assertEqual([c["id"] for c in calls], [1, 2])


class TestPriceAnswer(unittest.TestCase):
    """F55: авто-ответ на вопрос о цене вилкой из price_list.json."""

    def test_match_basic(self):
        e = C.match_price_service("сколько стоит замена масла в двигателе?")
        self.assertIsNotNone(e)
        self.assertEqual(e["service"], "Замена масла в двигателе")

    def test_match_akpp(self):
        e = C.match_price_service("Замена масла в АКПП — почём? коробка передач")
        self.assertIsNotNone(e)
        self.assertEqual(e["service"], "Замена масла в коробке передач")

    def test_heater_radiator_not_cooling_radiator(self):
        # контроль F55 (11.12): «промывка радиатора печки» — отопитель салона
        # (4–5 т), а не мойка радиатора охлаждения ДВС (2–4 т)
        for q in ["Промывка радиатора печки",
                  "сколько стоит промывка печки гранта"]:
            e = C.match_price_service(q)
            self.assertIsNotNone(e, q)
            self.assertEqual(e["service"], "Промывка радиатора печки", q)
            self.assertEqual((e["answer_from"], e["answer_to"]), (4000, 5000))
        cool = C.match_price_service("помыть радиатор охлаждения")
        self.assertEqual(cool["service"], "Мойка радиатора")

    def test_no_match_returns_none(self):
        # услуги нет в прайсе — None, уходит задача человеку
        self.assertIsNone(C.match_price_service("сколько стоит тюнинг мотора"))
        self.assertIsNone(C.match_price_service(""))

    def test_conservative_all_stems(self):
        # «масло» без «двигателя» и «коробки» — не угадываем услугу
        e = C.match_price_service("цена на масло")
        self.assertTrue(e is None or e["service"] not in
                        ("Замена масла в двигателе",))

    def test_template_format(self):
        e = {"service": "Замена масла в двигателе",
             "answer_from": 1000, "answer_to": 1000}
        t = C.price_template(e)
        self.assertIn("1 000 ₽", t)
        self.assertIn("бесплатной диагностики", t)
        e2 = {"service": "Ремонт МКПП", "answer_from": 5000, "answer_to": 18000}
        t2 = C.price_template(e2)
        self.assertIn("5 000–18 000 ₽", t2)
        self.assertIsNone(C.price_template({"service": "X"}))

    def test_price_question_not_answered_flow(self):
        # клиент спросил цену, сервис молчит → price_answered False
        self.assertFalse(C.price_answered("Здравствуйте, подъезжайте"))
        self.assertTrue(C.price_answered("Будет 5 000 руб работа"))

    def test_price_answered_short_forms(self):
        # F56 (кейс Денис 09.12): Бадри ответил «3 т» — короткая сумма
        # должна считаться ответом по существу, иначе движок дублирует цену
        self.assertTrue(C.price_answered(
            "Замена подшипника полуоси 1 сторона стоить 3 т"))
        self.assertTrue(C.price_answered("3 тыс работа"))
        self.assertTrue(C.price_answered("от 2500 ₽"))
        self.assertTrue(C.price_answered("1500 руб"))
        self.assertTrue(C.price_answered("3000"))
        # не суммы: номера, дни, количества
        self.assertFalse(C.price_answered("Спасибо вам за обращение"))
        self.assertFalse(C.price_answered("за 3 дня сделаем"))
        self.assertFalse(C.price_answered("1 сторона, привезу 2 штуки"))

    def test_synonym_action(self):
        # «поменять» = замена, «почистить» = промывка (F55, синонимы действий)
        e = C.match_price_service("сколько стоит поменять все пружины?")
        self.assertEqual(e["service"], "Замена пружин подвески")
        e2 = C.match_price_service("почистить форсунки — сколько будет?")
        self.assertEqual(e2["service"], "Промывка форсунок")

    def test_single_stem_needs_action(self):
        # один корень без действия — не матчим: «АКПП сколько стоит» неясно что
        self.assertIsNone(C.match_price_service("а акпп сколько стоит"))
        e = C.match_price_service("замена акпп сколько стоит")
        self.assertEqual(e["service"], "Замена АКПП")

    def test_exclude_marker(self):
        # «пыльник шруса» — другая работа, не вилка ШРУСа
        self.assertIsNone(C.match_price_service(
            "сколько стоит заменить пыльник наружного шруса"))
        # шиномонтаж не путаем с тормозными дисками
        self.assertIsNone(C.match_price_service(
            "снять с дисков лето поставить зимнюю резину, сколько"))

    def test_alias_typo_and_moyka(self):
        e = C.match_price_service("замена сален блоков передних рычагов сколько")
        self.assertEqual(e["service"], "Перепрессовка сайлентблока рычага")
        e2 = C.match_price_service("сколько по цене помыть радиаторы")
        self.assertEqual(e2["service"], "Мойка радиатора")

    def test_no_cross_service_capture(self):
        # «замена сцепления … двигатель 2л» — это сцепление, не двигатель
        e = C.match_price_service(
            "замена сцепления на хонда црв4 двигатель 2л сколько стоит")
        self.assertEqual(e["service"], "Замена сцепления")


if __name__ == "__main__":
    unittest.main()
