# Plan · 60

`find_errors` separa en `core/contract.py` lo inservible de lo que falta. La vista previa lo devuelve en `errors`. `useOrderContract` solo se detiene por errores y confirma únicamente si no queda ningún hueco. El servidor mantiene su comprobación al confirmar.

`format_missing_terms` añade a la fase de spec lo que debe resolver. Los contratos confirmados no lo reciben.
