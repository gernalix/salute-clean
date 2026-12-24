# Salute

[![CI](https://github.com/gernalix/salute-clean/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/gernalix/salute-clean/actions/workflows/ci.yml) [![Source checks](https://github.com/gernalix/salute-clean/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/gernalix/salute-clean/actions/workflows/checks.yml) [![CodeQL](https://github.com/gernalix/salute-clean/actions/workflows/codeql.yml/badge.svg?branch=main)](https://github.com/gernalix/salute-clean/actions/workflows/codeql.yml)

Strumenti Python e SQLite per organizzare un archivio sanitario locale. Lo [schema](migrations/011_schema.sql) in versione 11 espone dieci viste per consultare misure, referti, visite e cronologia. L’esempio contiene un’unica misura inventata.

## Prova in una directory temporanea

Su Linux servono Python 3.11 o successivo e il modulo standard `sqlite3`. Dalla radice del progetto esegui

```sh
umask 077
area=$(mktemp -d)
python3 -B tools/rebuild_salute_db.py --output "$area/demo.db"
python3 -B tools/rebuild_salute_db.py --empty --output "$area/empty.db"
python3 -B -m unittest discover -s tests -v
```

Il [percorso guidato](QUICKSTART.md) spiega come controllare integrità e conteggi. Il generatore crea solo nuovi file, protegge il nome `salute.db` e rifiuta una destinazione in Git. Lo schema è destinato a nuovi archivi. Non applicarlo a un database esistente.

## Conversione facoltativa

`tools/health_pipeline.py convert` accetta un export MinSP normalizzato di propria provenienza e produce viste locali SQLite, JSONL, CSV e Markdown. Usa `--source` e `--out` con percorsi esterni a Git. Aggiungi `--curated-db` solo se desideri includere un archivio locale distinto. Le annotazioni dell’utente vengono conservate.

`workflowy` e `all` richiedono il comando esterno `workflowy-import-md`. Le opzioni `--apply` e `--apply-workflowy` autorizzano un trasferimento e la sostituzione del contenuto di destinazione. Valuta prima dati e destinatario. Per la sola elaborazione locale usa `convert`.

## Protezione dei dati

- Conserva dati reali, allegati, generatori, esportazioni, credenziali e copie di sicurezza fuori dal repository. SQLite ordinario non cifra il file. Proteggi anche il volume e i backup.
- `tools/rebuild_salute_db.py --backup` usa l’API di backup SQLite sull’archivio privato `$XDG_DATA_HOME/salute/salute.db`, con base predefinita `~/.local/share`. Usalo solo su un archivio compatibile e autorizzato.
- GitHub Actions verifica dati sintetici, struttura, integrità, chiavi esterne, permessi, backup WAL, annotazioni e conversione. Le prove non richiedono account né accessi a dati reali. Non includere dati sanitari in segnalazioni o log.

Lo strumento organizza dati e non fornisce indicazioni cliniche.
