# cae-sweep-faulty

The faulty CAE campaign of the same fixture: a copied design point, a misnamed design point and a stray scratch file.

Expected findings, checkedCount and score are those of a real Egeria survey (Egeria 6.4-SNAPSHOT, 2026-12-07) of a folder holding this tree. `dp_006_pressure180/` is reported as UNEXPECTED_DIRECTORY; RE adds the hint "looks like a misnamed design point" beside it (recognition, not conformance). dp=004 has no kpis.json and dp=005 no input_deck.inp: the trellis profile requires them of a single-attempt design point, Egeria cannot say so yet, so the template marks them [optional] and no finding is expected here. See cae-sweep-faulty-gap1.

Gaps: gap 1 (see cae-sweep-faulty-gap1).

Source of expected.json: a real Egeria survey.
