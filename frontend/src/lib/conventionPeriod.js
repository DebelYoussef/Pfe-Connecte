function parseDateOnly(value) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value))
    return null;

  const [year, month, day] = value.split("-").map(Number);
  const date = new Date(2000, 0, 1, 12);
  date.setFullYear(year, month - 1, day);
  if (
    date.getFullYear() !== year ||
    date.getMonth() !== month - 1 ||
    date.getDate() !== day
  )
    return null;
  return date;
}

export function getConventionDateRange(values) {
  const startDate = parseDateOnly(values?.internshipStartDate);
  const endDate = parseDateOnly(values?.internshipEndDate);
  if (!startDate || !endDate || startDate > endDate) return null;
  return { startDate, endDate };
}
