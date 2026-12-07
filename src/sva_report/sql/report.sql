SELECT 'DEPURADO' AS ESCENARIO,
       TFUN001_GET_DNNUM_FROM_COID(
           T.CO_ID,
           TO_DATE(
               TRIM(T.PERIODO) || LPAD(TRIM(T.CICLO), 2, '0'),
               'YYYYMMDD'
           )
       ) AS LINEA,
       T.PERIODO,
       T.CICLO,
       T.DESC_PROD_USAGE_LONG_DESC,
       SUBSTR(
           T.DESC_PROD_USAGE_LONG_DESC,
           1,
           INSTR(T.DESC_PROD_USAGE_LONG_DESC, '|', 1) - 1
       ) AS TARRIF,
       Y.PROVEEDOR,
       SUM(
           CASE
               WHEN T.TARIFF_INFO_FLAG_TAX_FREE = 1 THEN T.COBRADO
               ELSE ROUND(T.COBRADO / 1.18, 2)
           END
       ) AS IMPORTE_SIN_IGV,
       SUM(T.COBRADO) AS IMPORTE_IGV
  FROM USRVALCBIO.KPI_TRAFICO_DEPURADO_SVA T
  LEFT JOIN USRVALCBIO.TBL_MAESTRA_TRAFICO_SVA Y
    ON TO_NUMBER(
           SUBSTR(
               T.DESC_PROD_USAGE_LONG_DESC,
               1,
               INSTR(T.DESC_PROD_USAGE_LONG_DESC, '|', 1) - 1
           )
       ) = Y.TARIFF_ID
 WHERE T.PERIODO BETWEEN :period_start AND :period_end
   AND T.RS_ID NOT IN (10)
 GROUP BY T.PERIODO,
          TFUN001_GET_DNNUM_FROM_COID(
              T.CO_ID,
              TO_DATE(
                  TRIM(T.PERIODO) || LPAD(TRIM(T.CICLO), 2, '0'),
                  'YYYYMMDD'
              )
          ),
          T.CICLO,
          T.DESC_PROD_USAGE_LONG_DESC,
          SUBSTR(
              T.DESC_PROD_USAGE_LONG_DESC,
              1,
              INSTR(T.DESC_PROD_USAGE_LONG_DESC, '|', 1) - 1
          ),
          Y.PROVEEDOR
 ORDER BY T.PERIODO, T.CICLO, LINEA, TARRIF
