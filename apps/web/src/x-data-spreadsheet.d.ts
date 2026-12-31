/**
 * Ambient type for the x-data-spreadsheet UMD deep import. The package ships
 * no types for the prebuilt dist bundle; we lazy-import it as an opaque
 * module and use the local XLWidget interface in ExcelSheet.tsx.
 */
declare module "x-data-spreadsheet/dist/xspreadsheet.js";
