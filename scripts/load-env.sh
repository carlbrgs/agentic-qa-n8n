# Charge .env sans l'exécuter comme du shell : chaque ligne CLE=valeur est
# exportée telle quelle (espaces compris, guillemets externes retirés), comme
# le fait docker compose. Évite qu'une valeur du type « Bearer <clé> » soit
# interprétée comme une commande. Usage : . scripts/load-env.sh
if [ -f .env ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    case "$line" in ''|'#'*) continue ;; esac
    key="${line%%=*}"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    val="${line#*=}"
    if [[ "$val" =~ ^\"(.*)\"$ || "$val" =~ ^\'(.*)\'$ ]]; then val="${BASH_REMATCH[1]}"; fi
    export "$key=$val"
  done < .env
fi
