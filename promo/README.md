# Spot di traccia (Remotion)

Spot promozionale dell'app, costruito con [Remotion](https://www.remotion.dev). **Solo dati finti**: tutto quello che si vede
viene da `demo-data.ts` (persona, conto, esercenti e importi inventati). Nessun file di questa cartella legge il database,
`.env`, `secrets/` o i movimenti reali, e il codice dell'app non viene modificato.

## Comandi

```bash
cd promo
npx remotion studio                 # anteprima (due composizioni: spot-16x9 e spot-9x16)
npx remotion render spot-16x9 out/spot-16x9.mp4
npx remotion render spot-9x16 out/spot-9x16.mp4
```

## Musica

`public/music.mp3` è la traccia usata dallo spot. È ricavata da `public/Spot traccia.mp3` (originale, 83 s a ~124 BPM), che resta
intatto:

```bash
ffmpeg -ss 4.925 -i "public/Spot traccia.mp3" -vn \
  -af "atempo=0.9674,atrim=0:38,afade=t=in:st=0:d=0.04,afade=t=out:st=36.5:d=1.5" -b:a 192k public/music.mp3
```

- `atempo=0.9674` porta il brano a 120 BPM (un battito = 15 fotogrammi) senza cambiare l'intonazione;
- `-ss 4.925` fa cadere l'ingresso del groove pieno al secondo 3 (entrata dei dispositivi);
- taglio a 38 s, dissolvenza finale di 1,5 s.

Senza `public/music.mp3` lo spot resta muto.

## Dove si cambia cosa

| Cosa | File |
|---|---|
| Dati demo (movimenti, bollette, budget, avviso) | `demo-data.ts` |
| Durata delle scene e momenti chiave | `src/timeline.ts` |
| Testi a schermo, camera, cornici dei dispositivi | `src/Spot.tsx` |
| Schermate dell'app (Panoramica, Movimenti, Contanti, Da rivedere, Budget, Ricorrenze) | `src/screens.tsx` |
| Barra, menu, schede, campi e pulsanti | `src/ui.tsx` |
| Colori, font, raggi (ricavati da `app.css` dell'app) | `src/theme.ts` |

## Note

- Icone: Material Symbols Outlined (Apache 2.0, `public/icons-LICENSE.txt`), le stesse dell'app. Logo: quello di traccia.
- Cornici di portatile e telefono disegnate a mano, senza marchi.
- Licenza Remotion: gratuita per privati e gruppi fino a 3 persone; per un uso aziendale serve una licenza
  (https://www.remotion.dev/docs/license).
