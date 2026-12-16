import pytest

from kdp_autopilot.research.amazon_urls import AmazonUrlError, canonical_url, normalize_asin, parse_amazon_url


@pytest.mark.parametrize("url", [
    "https://www.amazon.com/Some-Synthetic-Title/dp/B0TEST0001/ref=sr_1_3?keywords=x&qid=1",
    "https://www.amazon.com/dp/B0TEST0001",
    "http://amazon.com/gp/product/B0TEST0001",
    "www.amazon.com/dp/b0test0001?th=1",
    "https://smile.amazon.com/dp/B0TEST0001/",
    "https://www.amazon.com/gp/aw/d/B0TEST0001",
])
def test_parses_asin_and_strips_tracking(url):
    parsed = parse_amazon_url(url)
    assert parsed.asin == "B0TEST0001"
    assert parsed.canonical_url == "https://www.amazon.com/dp/B0TEST0001"


@pytest.mark.parametrize("url, message", [
    ("https://www.amazon.co.uk/dp/B0TEST0001", "This link is from amazon.co.uk"),
    ("https://evil.example/amazon.com/dp/B0TEST0001", "Not an Amazon link"),
    ("https://www.amazon.com.evil.example/dp/B0TEST0001", "not one of the Amazon stores"),
    ("https://user:pw@www.amazon.com/dp/B0TEST0001", "user name"),
    ("https://www.amazon.com:8443/dp/B0TEST0001", "port"),
    ("ftp://www.amazon.com/dp/B0TEST0001", "http"),
    ("https://www.amazon.com/s?k=nursing", "No book ID"),
    ("https://www.amazon.com/dp/SHORT", "No book ID"),
    ("", "empty"),
    ("https://www.amazon.com/dp/B0TEST0001 extra", "spaces"),
])
def test_rejects_bad_urls(url, message):
    with pytest.raises(AmazonUrlError, match=message):
        parse_amazon_url(url)


def test_rejects_overlong_url():
    with pytest.raises(AmazonUrlError, match="too long"):
        parse_amazon_url("https://www.amazon.com/dp/B0TEST0001?" + "x" * 2100)


def test_asin_helpers():
    assert normalize_asin(" b0test0002 ") == "B0TEST0002"
    assert canonical_url("b0test0002") == "https://www.amazon.com/dp/B0TEST0002"
    with pytest.raises(AmazonUrlError):
        normalize_asin("B0-TEST-01")


def test_each_store_reads_its_own_links():
    parsed = parse_amazon_url("https://www.amazon.de/Pflege/dp/B0TEST0001/ref=x?tag=y", "amazon.de")
    assert parsed.canonical_url == "https://www.amazon.de/dp/B0TEST0001"
    assert parse_amazon_url("https://www.amazon.co.uk/dp/B0TEST0002", "amazon.co.uk").asin == "B0TEST0002"
    with pytest.raises(AmazonUrlError, match="researched on Amazon.de"):
        parse_amazon_url("https://www.amazon.com/dp/B0TEST0001", "amazon.de")
    with pytest.raises(AmazonUrlError, match="not one of the Amazon stores"):
        parse_amazon_url("https://www.amazon.de.evil.example/dp/B0TEST0001", "amazon.de")
