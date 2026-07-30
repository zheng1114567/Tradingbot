from advanced_trading_agent.main import _infer_sector_from_question


def test_infer_sector_from_question_keeps_full_sector_name():
    assert _infer_sector_from_question("新能源汽车板块怎么样") == "新能源汽车"


def test_infer_sector_from_question_removes_leading_intent_word():
    assert _infer_sector_from_question("为什么半导体板块不好？") == "半导体"
