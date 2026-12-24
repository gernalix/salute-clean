# Salute · prova locale

Il progetto contiene lo schema SQLite, le viste e una misura sintetica. Per
eseguire le prove servono Python 3 e il modulo SQLite della libreria standard.
Dalla radice del progetto avvia i test e crea due archivi in una nuova directory
privata esterna al checkout.

```sh
umask 077
area="$(mktemp -d)"
python3 -B -m unittest discover -s tests -v
python3 -B tools/rebuild_salute_db.py --output "$area/demo.db"
python3 -B tools/rebuild_salute_db.py --empty --output "$area/empty.db"
```

Il primo archivio contiene la misura di esempio. Il secondo espone lo stesso
schema con le tabelle cliniche vuote. Per controllare il primo in sola lettura
con il client `sqlite3` esegui il comando seguente nella stessa shell.

```sh
sqlite3 -readonly "$area/demo.db" 'PRAGMA integrity_check; PRAGMA foreign_key_check; SELECT count(*) FROM measurements;'
```

Sono attese le righe `ok` e `1`. La verifica delle chiavi esterne non restituisce
righe. Il generatore rifiuta il nome riservato `salute.db`, le destinazioni già
occupate e i file ausiliari presenti. Per ripetere la prova usa nomi nuovi.

Lo [schema](migrations/011_schema.sql) definisce il contratto. Le
[righe dimostrative](tests/demo.sql) servono solo a verificare la struttura.
Database reali, generatori personali, referti, allegati e backup devono restare
in uno spazio privato separato da Git. Usa directory `0700` e file `0600`.
SQLite ordinario conserva i dati in chiaro. Proteggi anche il volume e le
copie di ripristino. Le credenziali appartengono al gestore di segreti.
