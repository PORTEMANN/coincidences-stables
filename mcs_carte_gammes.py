#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Scellement et ouverture unique de la carte GAMMES-MCS (MCS v2.0).

Usage :
    python mcs_carte_gammes.py --sceller   # démo synthétique, puis gel
    python mcs_carte_gammes.py             # ouverture unique sur la table ANU

Le RMS brut et le RMS/pas sont deux garanties distinctes. Sigma est leur
minimum sur toutes les déformations : la densité de B ne peut pas être
compensée par une moyenne. Le nul global permute les comptages entre Z fixes.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

RACINE = Path(__file__).resolve().parent
sys.path.insert(0, str(RACINE / "code"))
import mcs_score_v2 as mcs  # noqa: E402
import prng_chacha as prng  # noqa: E402

CARTE = RACINE / "carte_gammes_mcs.json"
DONNEES = (RACINE / ".." / "koilon-scale-e8" / "data" / "anu_table_2.csv").resolve()
ACTE = RACINE / "scellement" / "GEL-GAMMES-MCS.json"
JOURNAL_GEL = RACINE / "scellement" / "journal_gel_gammes_mcs.jsonl"
JOURNAL_DEMO = RACINE / "validation" / "journal_puissance_gammes_mcs.jsonl"
RESULTAT = RACINE / "resultats" / "gammes_mcs_resultats.json"
JOURNAL_EXEC = RACINE / "journal" / "JALON-GAMMES-MCS.jsonl"
GENESE_GEL = "GENESIS-MCS-V2-GEL-GAMMES"
GENESE_DEMO = "GENESIS-MCS-VALID-PUISSANCE-GAMMES"
GENESE_EXEC = "GENESIS-MCS-GAMMES"
CHAINER_DEPUIS_MCS27 = "f3e61dee869a236ffcdc8382f5cd4bfe1aabbcf40ed81de89344ba1baebf77f6"
DEPENDANCES = ("code/mcs_score_v2.py", "code/prng_chacha.py")
GARANTIES = ("RMS", "RMS_PAS")
GAMMES = {"A": 9.0 / 8.0, "B": 2.0 ** (1.0 / 12.0)}


def sha256_fichier(chemin: Path) -> str:
    return hashlib.sha256(chemin.read_bytes()).hexdigest()


def charger_carte() -> dict:
    return json.loads(CARTE.read_text(encoding="utf-8"))


def charger_table() -> list[tuple[int, str, int]]:
    with DONNEES.open(encoding="utf-8", newline="") as f:
        table = [(int(r["Z"]), r["symbol"], int(r["N_ANU"]))
                 for r in csv.DictReader(f)]
    table.sort(key=lambda x: x[0])
    if (len(table) != 92 or [x[0] for x in table] != list(range(1, 93))
            or table[0][2] != 18 or table[-1][2] != 4267
            or any(x[2] <= 0 for x in table)):
        raise ValueError("B3-FAIL machine : table ANU non conforme")
    return table


def rapports(comptages: list[int]) -> list[float]:
    return [comptages[i] / comptages[i - 1]
            for i in range(1, len(comptages))]


def distances(rr: list[float], generateur: float) -> list[float]:
    pas = math.log(generateur)
    out = []
    for r in rr:
        x = math.log(r)
        k = round(x / pas)
        out.append(abs(x - k * pas))
    return out


def rms(xs: list[float]) -> float:
    return math.sqrt(math.fsum(x * x for x in xs) / len(xs))


def composer_depuis_distances(da: list[float], db: list[float],
                              indices: list[int]) -> dict:
    a = [da[i] for i in indices]
    b = [db[i] for i in indices]
    pas_a, pas_b = math.log(GAMMES["A"]), math.log(GAMMES["B"])
    scores = {"A": {"RMS": rms(a), "RMS_PAS": rms(a) / pas_a},
              "B": {"RMS": rms(b), "RMS_PAS": rms(b) / pas_b}}
    mesures, marges, vainqueurs = {}, {}, {}
    for garantie in GARANTIES:
        sa, sb = scores["A"][garantie], scores["B"][garantie]
        mesures[garantie] = sa - sb
        marges[garantie] = abs(sa - sb) / max(sa, sb) if max(sa, sb) else 0.0
        vainqueurs[garantie] = ("NUL" if marges[garantie] < 0.005
                                else ("B" if sb < sa else "A"))
    return {"scores": scores, "m": mesures, "marges": marges,
            "vainqueurs": vainqueurs}


def mesurer(rr: list[float], indices: list[int] | None = None) -> dict:
    if indices is None:
        indices = list(range(len(rr)))
    return composer_depuis_distances(
        distances(rr, GAMMES["A"]), distances(rr, GAMMES["B"]), indices)


def projeter_sur_grille(rr: list[float], generateur: float) -> list[float]:
    pas = math.log(generateur)
    return [math.exp(round(math.log(r) / pas) * pas) for r in rr]


def parametres_nul(valeurs: list[float]) -> tuple[float, float]:
    mu = math.fsum(valeurs) / len(valeurs)
    u = math.sqrt(math.fsum((x - mu) ** 2 for x in valeurs) / len(valeurs))
    if u <= 1e-12:
        raise ValueError("B3-FAIL machine : nul dégénéré")
    return mu, u


def z_de(mesure: float, valeurs_nul: list[float]) -> float:
    mu, u = parametres_nul(valeurs_nul)
    return (mesure - mu) / u


def analyser(table: list[tuple[int, str, int]], nombre_nuls: int,
             empreinte_carte: str, empreinte_donnees: str) -> dict:
    """Rejoue observé, déformations, nul global et contrôles sans écrire."""
    comptages = [x[2] for x in table]
    rr = rapports(comptages)
    if len(rr) != 91:
        raise ValueError("B3-FAIL machine : 91 rapports exigés")

    cle_nul = hashlib.sha256(
        ("MCS-J4|GAMMES-MCS|" + empreinte_carte + "|" + empreinte_donnees)
        .encode("utf-8")).digest()
    gen_nul = prng.PRNGChaCha(cle_nul)
    gen_g3 = prng.PRNGChaCha(hashlib.sha256(cle_nul + b"|g3").digest())
    indices_g3 = sorted(int(i) for i in gen_g3.permutation(list(range(91)))[:73])
    deformations = {
        "g0_canonique": list(range(91)),
        "g1_sans_He": [i for i, z in enumerate(range(2, 93)) if z != 2],
        "g2_Z15_92": [i for i, z in enumerate(range(2, 93)) if 15 <= z <= 92],
        "g3_sous_echantillon_80": indices_g3,
    }
    observe = {g: mesurer(rr, idx) for g, idx in deformations.items()}
    nuls = {g: {q: [] for q in GARANTIES} for g in deformations}

    for _ in range(nombre_nuls):
        permutes = [int(x) for x in gen_nul.permutation(comptages)]
        rp = rapports(permutes)
        da, db = distances(rp, GAMMES["A"]), distances(rp, GAMMES["B"])
        for g, idx in deformations.items():
            courant = composer_depuis_distances(da, db, idx)
            for q in GARANTIES:
                nuls[g][q].append(courant["m"][q])

    z_par_g, stats_nul, p_empiriques = {}, {}, {}
    for g in deformations:
        stats_nul[g], p_empiriques[g] = {}, {}
        for q in GARANTIES:
            mu, u = parametres_nul(nuls[g][q])
            m_obs = observe[g]["m"][q]
            z = (m_obs - mu) / u
            z_par_g[g + "." + q] = z
            stats_nul[g][q] = {"mu": mu, "u": u, "m_obs": m_obs}
            b = sum(x >= m_obs - 1e-15 for x in nuls[g][q])
            p_empiriques[g][q] = (1 + b) / (len(nuls[g][q]) + 1)

    # Contrôles d'instrument : références plantées, même nul canonique.
    controles, detail_controles = {}, {}
    for nom, gamme, attente in (("c1_B_sur_grille", "B", 1),
                                ("c2_A_sur_grille", "A", -1)):
        ref = mesurer(projeter_sur_grille(rr, GAMMES[gamme]),
                      deformations["g0_canonique"])
        z_ref = {q: z_de(ref["m"][q], nuls["g0_canonique"][q])
                 for q in GARANTIES}
        controles[nom] = min(z_ref.values())
        detail_controles[nom] = {"z_par_garantie": z_ref,
                                 "attente_signe": attente,
                                 "m": ref["m"]}
    verdict = mcs.evaluer_v2(
        "DEFAULT", z_par_g, controles,
        attentes={"c1_B_sur_grille": 1, "c2_A_sur_grille": -1}).to_dict()
    sigma_par_garantie = {
        q: min(z_par_g[g + "." + q] for g in deformations) for q in GARANTIES
    }
    canon = observe["g0_canonique"]
    return {
        "carte": "GAMMES-MCS",
        "nombre_rapports": len(rr),
        "nombre_nuls": nombre_nuls,
        "empreinte_carte": empreinte_carte,
        "empreinte_donnees": empreinte_donnees,
        "match_original_rejoue": canon,
        "mediane_log_diagnostic": {
            gamme: (lambda d: (sorted(d)[len(d) // 2] if len(d) % 2 else
                    (sorted(d)[len(d) // 2 - 1] + sorted(d)[len(d) // 2]) / 2.0))(
                        distances(rr, GAMMES[gamme]))
            for gamme in GAMMES
        },
        "deformations": {g: {"indices": idx, "n": len(idx),
                             "observe": observe[g]} for g, idx in deformations.items()},
        "nul_global": stats_nul,
        "p_empiriques_faveur_B": p_empiriques,
        "z_par_garantie_et_deformation": z_par_g,
        "Sigma_par_garantie": sigma_par_garantie,
        "controles_detail": detail_controles,
        "verdict_moteur": verdict,
        "Sigma": verdict["sigma"],
        "verdict": verdict["verdict"],
        "victoire_RMS_structurelle": (
            canon["vainqueurs"]["RMS"] == "B"
            and canon["vainqueurs"]["RMS_PAS"] == "A"),
        "regle": "Sigma=min(RMS,RMS/pas) sur toutes les déformations ; aucune moyenne"
    }


def table_synthetique() -> list[tuple[int, str, int]]:
    """Population de démonstration, sans lecture ni usage des valeurs ANU."""
    gen = prng.PRNGChaCha(hashlib.sha256(
        b"GAMMES-MCS-DEMO-SYNTHETIQUE-20261208").digest())
    comptages = [18]
    for _ in range(1, 92):
        facteur = math.exp(gen.uniform(math.log(1.01), math.log(1.25)))
        comptages.append(max(comptages[-1] + 1,
                             round(comptages[-1] * facteur)))
    return [(z, "X" + str(z), n) for z, n in enumerate(comptages, 1)]


def sceller() -> int:
    for chemin in (ACTE, JOURNAL_GEL, JOURNAL_DEMO):
        if chemin.exists():
            raise FileExistsError("REFUS : un artefact de gel existe déjà : " + str(chemin))
    carte = charger_carte()
    if sha256_fichier(DONNEES) != carte["sources"]["donnees"]["sha256"]:
        raise ValueError("REFUS : empreinte des données différente de la carte")

    empreinte_carte = sha256_fichier(CARTE)
    table_demo = table_synthetique()
    brut_demo = json.dumps([x[2] for x in table_demo], separators=(",", ":"))
    empreinte_demo = hashlib.sha256(brut_demo.encode("ascii")).hexdigest()
    demo = analyser(table_demo, 2000, empreinte_carte, empreinte_demo)
    puissances = demo["verdict_moteur"]["puissances_controles"]
    aveugle = mcs.evaluer_v2(
        "DEFAULT", {"g0": 0.0}, {"c1": 0.1, "c2": -0.1},
        attentes={"c1": 1, "c2": -1}).to_dict()
    decision = ("SCELLABLE" if all(p >= 2.0 for p in puissances.values())
                and aveugle["verdict"] == "CS0" else "NON SCELLABLE")
    jc_demo = mcs.JournalChaine(str(JOURNAL_DEMO), GENESE_DEMO)
    jc_demo.ajouter({"type": "DEMONSTRATION_PUISSANCE_GAMMES",
                     "population": "92 comptages synthétiques, aucun comptage ANU",
                     "decision": decision, "controles": demo["controles_detail"],
                     "puissances": puissances, "banc_aveugle": aveugle["verdict"],
                     "verdict_synthetique": demo["verdict"],
                     "sigma_synthetique": demo["Sigma"]})
    ok_demo, nb_demo = mcs.JournalChaine.verifier(str(JOURNAL_DEMO), GENESE_DEMO)
    if decision != "SCELLABLE" or not ok_demo:
        print("NON SCELLABLE :", puissances, "banc aveugle", aveugle["verdict"])
        return 2

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    dependances = {rel: sha256_fichier(RACINE / rel) for rel in DEPENDANCES}
    jc_gel = mcs.JournalChaine(str(JOURNAL_GEL), GENESE_GEL)
    jc_gel.ajouter({"type": "LIEN_GEL_CARTES",
                    "chainon_precedent": CHAINER_DEPUIS_MCS27})
    jc_gel.ajouter({
        "type": "GEL_GAMMES_MCS", "horodatage_utc": ts,
        "carte": "carte_gammes_mcs.json", "sha256_carte": empreinte_carte,
        "script": "mcs_carte_gammes.py", "sha256_script": sha256_fichier(Path(__file__)),
        "sha256_donnees": carte["sources"]["donnees"]["sha256"],
        "dependances": dependances,
        "demonstration_puissance": {
            "script": sha256_fichier(Path(__file__)),
            "journal": sha256_fichier(JOURNAL_DEMO)},
        "chaine_demo_verifiee": ok_demo, "records_demo": nb_demo})
    acte = {
        "acte": "GEL DE LA CARTE GAMMES-MCS (jalon 3 v2)",
        "horodatage_utc": ts,
        "convention": "SHA-256 des octets courants ; carte et script immuables après cet acte",
        "carte": "carte_gammes_mcs.json", "sha256_carte": empreinte_carte,
        "script": "mcs_carte_gammes.py", "sha256_script": sha256_fichier(Path(__file__)),
        "donnees": carte["sources"]["donnees"],
        "dependances": dependances,
        "demonstration_puissance": {
            "journal": "validation/journal_puissance_gammes_mcs.jsonl",
            "sha256_journal": sha256_fichier(JOURNAL_DEMO),
            "decision": decision},
        "genese_journal": GENESE_GEL,
        "chainon_precedent_gel_cartes": CHAINER_DEPUIS_MCS27,
        "tete_journal": jc_gel.prev_hash}
    ACTE.write_text(json.dumps(acte, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    print(json.dumps({"gel": "GAMMES-MCS", "decision": decision,
                      "sha256_carte": empreinte_carte,
                      "sha256_script": acte["sha256_script"],
                      "tete_journal_gel": jc_gel.prev_hash,
                      "puissances_demo": puissances}, indent=2))
    return 0


def ouvrir() -> int:
    if RESULTAT.exists() or JOURNAL_EXEC.exists():
        raise FileExistsError("REFUS : ouverture unique, résultat ou journal déjà présent")
    acte = json.loads(ACTE.read_text(encoding="utf-8"))
    controles_hash = {
        "carte": sha256_fichier(CARTE) == acte["sha256_carte"],
        "script": sha256_fichier(Path(__file__)) == acte["sha256_script"],
        "donnees": sha256_fichier(DONNEES) == acte["donnees"]["sha256"],
        "demo": sha256_fichier(JOURNAL_DEMO) == acte["demonstration_puissance"]["sha256_journal"],
        "dependances": all(sha256_fichier(RACINE / rel) == h
                           for rel, h in acte["dependances"].items()),
    }
    if not all(controles_hash.values()):
        raise ValueError("REFUS : scellement rompu : " + json.dumps(controles_hash))
    ok_gel, nb_gel = mcs.JournalChaine.verifier(str(JOURNAL_GEL), GENESE_GEL)
    if not ok_gel:
        raise ValueError("REFUS : journal de gel invalide")

    table = charger_table()
    resultat = analyser(table, 10000, acte["sha256_carte"],
                        acte["donnees"]["sha256"])
    resultat["scellement"] = {
        "acte": "scellement/GEL-GAMMES-MCS.json",
        "horodatage_utc": acte["horodatage_utc"],
        "sha256_script": acte["sha256_script"],
        "journal_gel_records_verifies": nb_gel,
        "execution": "unique ; aucun --verify ni accès ANU/18"
    }
    RESULTAT.write_text(json.dumps(resultat, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    empreinte_resultat = sha256_fichier(RESULTAT)
    canon = resultat["match_original_rejoue"]
    lecture = (
        f"{resultat['verdict']} (Sigma={resultat['Sigma']:+.6f}). "
        f"RMS : A={canon['scores']['A']['RMS']:.9f}, "
        f"B={canon['scores']['B']['RMS']:.9f}, vainqueur={canon['vainqueurs']['RMS']} ; "
        f"RMS/pas : A={canon['scores']['A']['RMS_PAS']:.9f}, "
        f"B={canon['scores']['B']['RMS_PAS']:.9f}, vainqueur={canon['vainqueurs']['RMS_PAS']}. "
        "Les deux métriques sont deux garanties et Sigma est leur minimum : "
        "la victoire brute de B est structurelle et ne compense pas son inversion normalisée. "
        "Carte rétrospective : aucune validation des ANU ou des gammes."
    )
    jc = mcs.JournalChaine(str(JOURNAL_EXEC), GENESE_EXEC)
    jc.ajouter({"type": "GENESE_GAMMES_MCS", "gel_acte": "scellement/GEL-GAMMES-MCS.json",
                "tete_gel": acte["tete_journal"], "execution_unique": True})
    jc.ajouter({"type": "ACQUISITION_GAMMES_MCS",
                "source": "../koilon-scale-e8/data/anu_table_2.csv",
                "sha256": acte["donnees"]["sha256"], "n_nucleides": 92,
                "n_rapports": 91, "nul_global_permutations": 10000})
    jc.ajouter({"type": "CODE_GAMMES_MCS", "fichier": "mcs_carte_gammes.py",
                "sha256": acte["sha256_script"], "dependances": acte["dependances"]})
    jc.ajouter({"type": "RESULTAT_GAMMES_MCS",
                "fichier": "resultats/gammes_mcs_resultats.json",
                "sha256": empreinte_resultat, "Sigma": resultat["Sigma"],
                "Sigma_par_garantie": resultat["Sigma_par_garantie"],
                "verdict": resultat["verdict"]})
    jc.ajouter({"type": "LECTURE_GAMMES_MCS", "lecture": lecture})
    ok_exec, nb_exec = mcs.JournalChaine.verifier(str(JOURNAL_EXEC), GENESE_EXEC)
    if not ok_exec:
        raise ValueError("journal d'exécution invalide après écriture")
    print(json.dumps({
        "verdict": resultat["verdict"], "Sigma": resultat["Sigma"],
        "Sigma_par_garantie": resultat["Sigma_par_garantie"],
        "vainqueurs_canoniques": canon["vainqueurs"],
        "marges_canoniques": canon["marges"],
        "victoire_RMS_structurelle": resultat["victoire_RMS_structurelle"],
        "journal_chaine_valide": ok_exec, "records_execution": nb_exec,
        "tete_journal_execution": jc.prev_hash,
        "sha256_resultat": empreinte_resultat,
        "lecture": lecture}, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sceller", action="store_true",
                        help="démonstration synthétique puis gel ; aucune ouverture ANU")
    args = parser.parse_args()
    return sceller() if args.sceller else ouvrir()


if __name__ == "__main__":
    raise SystemExit(main())
