from modules.content.intent_guard import audit_content, editorial_contract


def _codes(text, kind="priere", language="fr"):
    return {issue.code for issue in audit_content(text, kind, language)}


def test_prayer_accepts_direct_french_prayer():
    text = "Seigneur, je viens à toi avec mes inquiétudes. Donne-moi ta paix. Amen."
    assert _codes(text) == set()


def test_prayer_rejects_audience_role_and_production_direction():
    text = "Seigneur, mon amour, répète avec moi. (29 mots)"
    codes = _codes(text)
    assert "PRAYER_AUDIENCE_ROLE" in codes
    assert "STAGE_DIRECTION" in codes


def test_prayer_rejects_language_leak_and_handle():
    text = "Seigneur, May the peace be with you. @user123, garde-moi dans ta paix."
    codes = _codes(text)
    assert "LANGUAGE_LEAK_EN" in codes
    assert "USER_HANDLE" in codes


def test_bible_reference_is_not_an_user_handle():
    codes = _codes("Seigneur, tu es mon berger, comme le rappelle le Psaume 23:4. Amen.")
    assert "USER_HANDLE" not in codes


def test_contract_is_specific_to_content_type():
    assert "seul destinataire du texte est Dieu" in editorial_contract("priere", "fr")
    assert "seul narrateur cohérent" in editorial_contract("storytelling", "fr")


def test_guided_prayer_pause_requires_an_explicit_transition():
    bad = "Seigneur, répète avec moi : je garde la foi. Amen."
    good = "Seigneur, je t'aime. Je t'invite maintenant à dire dans ton cœur : je garde la foi. Seigneur, affermis-moi. Amen."
    assert "PRAYER_AUDIENCE_ROLE" in _codes(bad)
    assert "PRAYER_AUDIENCE_ROLE" not in _codes(good)


def test_guided_transition_never_allows_inappropriate_address():
    text = "Seigneur, je t'invite maintenant à dire dans ton cœur : je garde la foi, mon amour. Amen."
    assert "PRAYER_INAPPROPRIATE_ADDRESS" in _codes(text)
