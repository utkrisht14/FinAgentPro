from finsight.workflows.research import route_question


def test_routing():
    assert route_question("Why did FCF and operating margin change?") == ["fundamentals"]
    assert route_question("Latest 10-K risk factors") == ["risk"]
    assert route_question("Price volatility and drawdown") == ["market"]
    assert len(route_question("Analyse Microsoft")) == 3
