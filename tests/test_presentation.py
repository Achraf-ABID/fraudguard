"""Présentation de l'équipe (presentation/) : la page se construit et chaque lien mène quelque part."""

from __future__ import annotations

import re

import pytest

from presentation import construire as c

HTML = c.construire()
SLIDES = re.findall(r'<section class="slide[^"]*" id="([^"]+)"([^>]*)>', HTML)
IDS = [i for i, _ in SLIDES]


def test_chaque_partie_a_au_moins_une_slide():
    for partie in c.parties():
        assert '<section class="slide' in partie.read_text(encoding="utf-8"), partie.name


def test_id_uniques_et_couverture_en_premier():
    assert len(IDS) == len(set(IDS)), [i for i in IDS if IDS.count(i) > 1]
    assert IDS[0] == "cover"


def test_slides_principales_et_cachees():
    for ident, attributs in SLIDES:
        genre = re.search(r'data-kind="(\w+)"', attributs)
        assert genre and genre.group(1) in ("main", "detail"), ident
        if genre.group(1) == "detail":
            parent = re.search(r'data-parent="([^"]+)"', attributs)
            assert parent and parent.group(1) in IDS, f"{ident} : data-parent inconnu"


def test_chaque_clic_mene_a_une_slide():
    cibles = set(re.findall(r'data-go="([^"]+)"', HTML))
    assert cibles, "aucun lien"
    assert cibles <= set(IDS), cibles - set(IDS)


def test_chaque_page_cachee_est_atteignable():
    cibles = set(re.findall(r'data-go="([^"]+)"', HTML))
    for ident, attributs in SLIDES:
        if 'data-kind="detail"' in attributs:
            assert ident in cibles, f"{ident} : aucun clic n'y mène"


def test_chaque_choix_a_son_panneau():
    """Dans une slide, chaque élément cliquable data-var montre un panneau data-g, et inversement."""
    for section in re.findall(r'<section class="slide.*?</section>', HTML, flags=re.DOTALL):
        choix = set(re.findall(r'data-var="([^"]+)"', section))
        panneaux = set(re.findall(r'data-g="([^"]+)"', section))
        assert choix == panneaux, (choix ^ panneaux)
        assert len(re.findall(r'class="[^"]*\bchoisie\b', section)) == (1 if choix else 0)


def test_chaque_image_s_agrandit():
    """La loupe agrandit les .fig : chaque image doit être dans un <div class="fig">."""
    for m in re.finditer(r"<img ", HTML):
        avant = HTML[: m.start()]
        assert avant.rfind('<div class="fig') > avant.rfind("</div>"), HTML[m.start(): m.start() + 80]


def test_images_integrees_et_decrites():
    assert "{{" not in HTML
    for balise in re.findall(r"<img [^>]*>", HTML):
        assert 'src="data:image/png;base64,' in balise
        assert re.search(r'alt="[^"]+"', balise), balise[:80]


def test_image_manquante_signalee(tmp_path):
    (tmp_path / "images").mkdir()
    with pytest.raises(FileNotFoundError, match="absente"):
        c.images('<img src="{{absente}}">', tmp_path / "images")


def test_typographie_francaise_hors_balises():
    sortie = c.typographie('<p style="a:b">Coût : 1 852 394 $ « ok »</p><script>x ? y : z</script>')
    assert "Coût : 1 852 394 $ « ok »" in sortie
    assert 'style="a:b"' in sortie and "x ? y : z" in sortie


def test_main_ecrit_la_page(tmp_path):
    sortie = tmp_path / "p.html"
    assert c.main(["-o", str(sortie)]) == 0
    assert sortie.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")
