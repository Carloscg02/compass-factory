# Comprobación de la 76

- [x] CA-1 · Desglose estable por cohorte y encargo.
  - **Prueba Observada**: seis pruebas nuevas fallaron en a4cb04c. Las 62 de informe y división pasan con el cambio. test_order_usage_by_intervention_keeps_shared_discovery_apart comprueba las seis categorías y un Discovery común.
- [x] CA-2 · Conservar consumos.
  - **Prueba Observada**: test_usage_by_intervention_reconciles_and_prices_each_category reconcilia el reintento y el Discovery individual. En 120 ordenaciones sintéticas con caché, todos los campos previos coincidieron con a4cb04c y los subtotales sumaron los totales en ambas vistas.
- [x] CA-3 · Mostrar lo conocido y evitar medias engañosas.
  - **Prueba Observada**: test_usage_by_intervention_zero_verified_subscription_and_partial y test_usage_by_intervention_mixed_category_without_receipts_is_not_free separan cero, cuota y datos ausentes. test_usage_by_intervention_does_not_distribute_undelivered_cost compara 2 USD directos con 5 USD globales. test_text_report_summarizes_usage_by_intervention verifica la CLI.
