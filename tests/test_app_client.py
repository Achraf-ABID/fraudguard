"""Tests du client API du site (M4) : jeton envoyé, chemins du contrat docs/api.md, format d'erreur."""

import json

import httpx
import pytest

from app.client import ApiClient, ApiError


def client(gestionnaire, jeton="jeton-1"):
    http = httpx.Client(base_url="http://api", transport=httpx.MockTransport(gestionnaire))
    return ApiClient("http://api", jeton=lambda: jeton, http=http)


def test_envoie_le_jeton_et_lit_le_json():
    vu = {}

    def api(request):
        vu["auth"] = request.headers["Authorization"]
        vu["chemin"] = request.url.path
        return httpx.Response(200, json={"transactions": 3})

    assert client(api).stats_today() == {"transactions": 3}
    assert vu == {"auth": "Bearer jeton-1", "chemin": "/stats/today"}


@pytest.mark.parametrize(("appel", "methode", "chemin"), [
    (lambda c: c.score({"amount": 1}), "POST", "/score"),
    (lambda c: c.fiche_client(102, motif="a-1"), "GET", "/clients/102"),
    (lambda c: c.bloquer_carte("abc", "a-1"), "POST", "/cards/abc/block"),
    (lambda c: c.traiter_alerte("a-1", "confirmee"), "PATCH", "/alerts/a-1"),
    (lambda c: c.reseau("102"), "GET", "/graph/102"),
    (lambda c: c.rgpd_effacer(102, "demande"), "POST", "/rgpd/102/erase"),
    (lambda c: c.regler_seuils(0.4, 0.9, simuler=True), "PUT", "/config/thresholds"),
])
def test_chemins_du_contrat(appel, methode, chemin):
    vu = {}

    def api(request):
        vu.update(methode=request.method, chemin=request.url.path, query=dict(request.url.params))
        return httpx.Response(200, json={})

    appel(client(api))
    assert (vu["methode"], vu["chemin"]) == (methode, chemin)


def test_parametres_vides_non_envoyes():
    vu = {}

    def api(request):
        vu.update(dict(request.url.params))
        return httpx.Response(200, json={"items": []})

    client(api).fiche_client(102, motif=None)
    assert "motif" not in vu


def test_simulation_des_seuils():
    vu = {}

    def api(request):
        vu["query"] = dict(request.url.params)
        vu["corps"] = json.loads(request.content)
        return httpx.Response(200, json={"simulation": True})

    client(api).regler_seuils(0.45, 0.9, simuler=True)
    assert vu == {"query": {"simuler": "true"}, "corps": {"seuil_3ds": 0.45, "seuil_refus": 0.9}}


def test_format_d_erreur_commun():
    def api(request):
        return httpx.Response(409, json={"error": {"code": "carte_deja_bloquee",
                                                   "message": "La carte est déjà bloquée.", "request_id": "b6f1"}})

    with pytest.raises(ApiError) as e:
        client(api).bloquer_carte("abc", "a-1")
    assert (e.value.status, e.value.code, e.value.message, e.value.request_id) == \
        (409, "carte_deja_bloquee", "La carte est déjà bloquée.", "b6f1")


def test_erreur_sans_corps_json():
    with pytest.raises(ApiError) as e:
        client(lambda r: httpx.Response(403, text="Forbidden")).audit()
    assert e.value.status == 403
    assert "rôle" in e.value.message


def test_limite_de_debit():
    with pytest.raises(ApiError) as e:
        client(lambda r: httpx.Response(429, headers={"Retry-After": "12"})).score({})
    assert "12 s" in e.value.message


def test_api_injoignable():
    def panne(request):
        raise httpx.ConnectError("refusé")

    with pytest.raises(ApiError) as e:
        client(panne).stats_today()
    assert e.value.status == 503


def test_export_rgpd_en_octets():
    def api(request):
        return httpx.Response(200, json={"client": {"client_id": 102}})

    assert json.loads(client(api).rgpd_export(102)) == {"client": {"client_id": 102}}
