/* Keep the independent live browser grader outside the prompt and runtime. */
function gradeReasoningPrices(answer) {
  try {
    const value = JSON.parse(answer.trim());
    return value !== null && typeof value === "object" && !Array.isArray(value)
      && Object.keys(value).length === 2 && value.pen === 2 && value.notebook === 10;
  } catch {
    return false;
  }
}

module.exports = { gradeReasoningPrices };
